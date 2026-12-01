/**
 * SCP bypass-regression tests.
 *
 * These lock down the condition shapes introduced by the production-blocker
 * security review. Each assertion corresponds to a specific bypass that
 * slipped through the previous SCP bodies:
 *
 *   - SCP-02: `Null`-only gate allowed empty-string GuardrailIdentifier —
 *             now paired with an allow-list `ForAllValues:StringNotEquals`.
 *   - SCP-03: `StringNotEqualsIfExists` on `aws:SourceVpce` made the key's
 *             absence satisfy the condition → public calls skipped the
 *             deny — now accompanied by a `Null: aws:SourceVpce = true`
 *             twin deny.
 *   - SCP-04: same bypass / same fix as SCP-03.
 *   - Protected business exceptions: a matching mutable role name was enough
 *             to inherit authority. Exact IAM role ARN and immutable RoleId
 *             are now enforced by independent Denies.
 *
 * Business SCPs carry a `PrincipalIsAWSService=false` guard so
 * AWS-owned service principals (Config, GuardDuty, CloudTrail, …) are not
 * self-denied.
 *
 * SCP-14 (the opt-in tenant-tag guard for accounts that several tenants
 * share) is covered at the end: a refusal for every way a principal could
 * move a Runtime, a Tool Gateway or itself to another tenant, or create one
 * for another tenant, each beside the request that must still pass; what
 * each kind of principal may do, with the create of a Runtime, a Gateway, a
 * Runtime endpoint and a harness held the way Amazon Bedrock AgentCore was
 * measured to authorize it; the three earlier forms of the statements, each
 * with what its live measurement found and the request that shows it
 * closed; and the statements of the operator guide kept equal to the code,
 * every one of them, to the byte.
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
  TENANT_TAG_GUARD_CLAIMABLE_RESOURCES,
  TENANT_TAG_GUARD_CREATE_ACTIONS,
  TENANT_TAG_GUARD_PRINCIPAL_SIDS,
  TENANT_TAG_GUARD_RESOURCES,
  TENANT_TAG_GUARD_RESOURCE_SIDS,
  tenantTagGuardStatements,
  tenantTagOtherSpellingPatterns,
} from "../../packages/organizations/src/scps/index";
import {
  allowedModelArns,
  PLATFORM_APPROVED_REGIONS,
} from "@agenticai/platform-baselines";
import { authorityFixture } from "../fixtures/protected-authority";

const PLATFORM_GUARDRAIL_ADMIN_ROLE_ARN =
  "arn:aws:iam::111111111111:role/AgenticAI-GuardrailAdmin";
const APPROVED_GUARDRAIL_IDS = [
  "arn:aws:bedrock:us-west-2:111111111111:guardrail/platformdefault",
];
const PLATFORM_ACCOUNT_ID = "222222222222";
const WORKLOAD_ACCOUNT_ID = "333333333333";
const ALLOWED_TOOL_TARGET_ARNS = [
  "arn:aws:lambda:us-west-2:333333333333:function:tool-search",
  "arn:aws:lambda:us-west-2:333333333333:function:tool-weather",
];

function renderSet(
  opts: {
    approvedGuardrailIds?: readonly string[];
    platformAccountId?: string;
    gatewayAdminWorkloadAccountIds?: readonly string[];
    allowedToolTargetArns?: readonly string[];
    protectedAuthorityManifest?: unknown;
  } = {},
) {
  return buildScpSet({
    allowedModelArns: allowedModelArns("us-west-2"),
    approvedRegions: PLATFORM_APPROVED_REGIONS,
    platformGuardrailAdminRoleArn: PLATFORM_GUARDRAIL_ADMIN_ROLE_ARN,
    approvedGuardrailIds: opts.approvedGuardrailIds,
    approvedAgentCoreVpceIds: ["vpce-0a1b2c3d4e5f60001"],
    approvedBedrockVpceIds: ["vpce-0a1b2c3d4e5f60002"],
    platformAccountId: opts.platformAccountId,
    gatewayAdminWorkloadAccountIds: opts.gatewayAdminWorkloadAccountIds,
    allowedToolTargetArns: opts.allowedToolTargetArns,
    protectedAuthorityManifest:
      "protectedAuthorityManifest" in opts
        ? opts.protectedAuthorityManifest
        : opts.gatewayAdminWorkloadAccountIds
          ? authorityFixture({
              governedAccountIds: opts.gatewayAdminWorkloadAccountIds,
            })
          : undefined,
  });
}

/**
 * IAM condition-evaluation model used by the bypass-regression tests below.
 *
 * `ArnNotLike` / `ArnLike` on `aws:PrincipalArn` treats the candidate ARN as
 * a glob-matched string (standard-globs only: `*` and `?`). These helpers
 * mirror that semantics so the regression tests do not depend on live IAM.
 */
function arnLikeMatch(pattern: string, candidate: string): boolean {
  // Escape regex metacharacters, then replace glob wildcards.
  const re = new RegExp(
    "^" +
      pattern
        .replace(/[-[\]{}()+.,\\^$|#\s]/g, "\\$&")
        .replace(/\*/g, ".*")
        .replace(/\?/g, ".") +
      "$",
  );
  return re.test(candidate);
}
function arnNotLikeFires(
  patterns: readonly string[],
  candidate: string,
): boolean {
  // Deny fires iff the candidate does NOT match ANY of the allowed patterns.
  return !patterns.some((p) => arnLikeMatch(p, candidate));
}
function arnLikeFires(patterns: readonly string[], candidate: string): boolean {
  return patterns.some((p) => arnLikeMatch(p, candidate));
}

/** Bounded IAM condition model for the rendered business identity gates. */
function principalGateDenies(
  statements: any[],
  action: string,
  context: Record<string, string>,
): boolean {
  return statements.some((statement) => {
    if (!statement.Action.includes(action)) return false;
    return Object.entries(statement.Condition ?? {}).every(([operator, values]) =>
      Object.entries(values as Record<string, string | string[]>).every(([key, raw]) => {
        const expected = [raw].flat();
        const actual = context[key];
        if (operator === "ArnNotEquals") {
          return actual === undefined || !expected.includes(actual);
        }
        if (operator === "StringNotLike") {
          return actual === undefined || !expected.some((pattern) => arnLikeMatch(pattern, actual));
        }
        if (operator === "BoolIfExists") {
          return actual === undefined || expected.includes(actual);
        }
        throw new Error(`Unexpected identity-gate operator ${operator}`);
      }),
    );
  });
}

describe("SCP bypass regression — SCP-02 (empty-string GuardrailIdentifier)", () => {
  it("with approvedGuardrailIds emits the Null gate, the ARN allow-list Deny and the empty-string twin", () => {
    const scp02 = renderSet({
      approvedGuardrailIds: APPROVED_GUARDRAIL_IDS,
    })[1];
    const parsed = scp02.body as any;

    const nullStmt = parsed.Statement.find(
      (s: any) => s.Condition?.Null?.["bedrock:GuardrailIdentifier"] === "true",
    );
    expect(nullStmt).toBeDefined();

    // ARN operators: the key is ARN-typed and may carry `<arn>:<version>`.
    // (`ForAllValues:` on this single-valued key was flagged overly
    // permissive by Access Analyzer, 2026-09-25.)
    const allowListStmt = parsed.Statement.find(
      (s: any) => s.Condition?.ArnNotLike?.["bedrock:GuardrailIdentifier"],
    );
    expect(allowListStmt).toBeDefined();
    expect(
      allowListStmt.Condition.ArnNotLike["bedrock:GuardrailIdentifier"],
    ).toEqual([APPROVED_GUARDRAIL_IDS[0], `${APPROVED_GUARDRAIL_IDS[0]}:*`]);

    // ARN operators do not match an empty value; the explicit twin closes
    // the `GuardrailIdentifier=""` bypass (live IAM evaluator, 2026-09-25).
    const emptyStmt = parsed.Statement.find(
      (s: any) => s.Condition?.StringEquals?.["bedrock:GuardrailIdentifier"] === "",
    );
    expect(emptyStmt).toBeDefined();
    expect(scp02.bodyJson).not.toContain("ForAllValues");
  });

  it("falls back to Null-only gate when approvedGuardrailIds is omitted (with warning)", () => {
    const warn = jest.spyOn(console, "warn").mockImplementation(() => {});
    try {
      const scp02 = renderSet()[1];
      const parsed = scp02.body as any;
      expect(parsed.Statement).toHaveLength(2);
      expect(
        parsed.Statement[0].Condition.Null["bedrock:GuardrailIdentifier"],
      ).toBe("true");
      expect(parsed.Statement[1].Sid).toBe("DenyDirectMantleInferenceNoAuthority");
      expect(warn).toHaveBeenCalledWith(
        expect.stringContaining("TODO-APPROVED-GUARDRAILS"),
      );
    } finally {
      warn.mockRestore();
    }
  });
});

describe("SCP bypass regression — SCP-03 (IfExists on aws:SourceVpce)", () => {
  it("emits both the StringNotEquals VPCE deny AND the Null-source-VPCE twin deny", () => {
    const scp03 = renderSet()[2];
    const parsed = scp03.body as any;

    const vpceDeny = parsed.Statement.find(
      (s: any) => s.Condition?.StringNotEquals?.["aws:SourceVpce"],
    );
    expect(vpceDeny).toBeDefined();
    // No IfExists suffix — absence must no longer skip the deny.
    expect(vpceDeny.Condition.StringNotEqualsIfExists).toBeUndefined();

    const nullDeny = parsed.Statement.find(
      (s: any) => s.Condition?.Null?.["aws:SourceVpce"] === "true",
    );
    expect(nullDeny).toBeDefined();
    expect(nullDeny.Action).toEqual(["bedrock-agentcore:*"]);
  });
});

describe("SCP bypass regression — SCP-04 (IfExists on aws:SourceVpce)", () => {
  it("emits both the StringNotEquals VPCE deny AND the Null-source-VPCE twin deny", () => {
    const scp04 = renderSet()[3];
    const parsed = scp04.body as any;

    const vpceDeny = parsed.Statement.find(
      (s: any) => s.Condition?.StringNotEquals?.["aws:SourceVpce"],
    );
    expect(vpceDeny).toBeDefined();
    expect(vpceDeny.Condition.StringNotEqualsIfExists).toBeUndefined();

    const nullDeny = parsed.Statement.find(
      (s: any) => s.Condition?.Null?.["aws:SourceVpce"] === "true",
    );
    expect(nullDeny).toBeDefined();
    expect(nullDeny.Action).toContain("bedrock:ApplyGuardrail");
  });
});

describe("SCP bypass regression — SCP-05 default API compatibility", () => {
  it("preserves the exact configured role discriminator when no protected manifest is selected", () => {
    const scp05 = renderSet()[4];
    const parsed = scp05.body as any;
    const stmt = parsed.Statement[0];
    expect(stmt.Condition.ArnNotLike).toBeDefined();
    expect(stmt.Condition.StringNotEquals).toBeUndefined();
    const arns: string[] = stmt.Condition.ArnNotLike["aws:PrincipalArn"];
    expect(arns).toEqual(
      expect.arrayContaining([
        "arn:aws:iam::111111111111:role/AgenticAI-GuardrailAdmin",
        "arn:aws:sts::111111111111:assumed-role/AgenticAI-GuardrailAdmin/*",
      ]),
    );
  });

  it("with a manifest requires both the approved admin ARN and its immutable RoleId", () => {
    const manifest = authorityFixture({ governedAccountIds: [WORKLOAD_ACCOUNT_ID] });
    const admin = manifest.roles.find((role) => role.id === "central-owner")!;
    const statements = (renderSet({ protectedAuthorityManifest: manifest })[4].body as any).Statement;
    expect(statements).toHaveLength(2);
    expect(statements.find((statement: any) => statement.Condition.ArnNotEquals)
      .Condition.ArnNotEquals["aws:PrincipalArn"]).toEqual([admin.arn]);
    expect(statements.find((statement: any) => statement.Condition.StringNotLike)
      .Condition.StringNotLike["aws:userid"]).toEqual([`${admin.roleId}:*`]);
    expect(statements.every((statement: any) =>
      !(statement.Condition.ArnNotEquals && statement.Condition.StringNotLike),
    )).toBe(true);
    for (const action of [
      "bedrock:CreateGuardrail",
      "bedrock:UpdateGuardrail",
      "bedrock:DeleteGuardrail",
      "bedrock:CreateGuardrailVersion",
    ]) {
      const legitimate: Record<string, string> = {
        "aws:PrincipalArn": admin.arn,
        "aws:userid": `${admin.roleId}:approved-session`,
        "aws:PrincipalIsAWSService": "false",
      };
      expect(principalGateDenies(statements, action, legitimate)).toBe(false);
      expect(principalGateDenies(statements, action, {
        ...legitimate,
        "aws:userid": "AROA99999999999999999:recreated-role",
      })).toBe(true);
      expect(principalGateDenies(statements, action, {
        ...legitimate,
        "aws:PrincipalArn": `${admin.arn}-lookalike`,
      })).toBe(true);
      const missingEntity = { ...legitimate };
      delete missingEntity["aws:userid"];
      expect(principalGateDenies(statements, action, missingEntity)).toBe(true);
    }
  });
});

describe("SCP bypass regression — AWS-service principal self-denial guard", () => {
  it("SCPs 02, 03, 04, 05 all carry PrincipalIsAWSService=false on every statement", () => {
    const set = renderSet({ approvedGuardrailIds: APPROVED_GUARDRAIL_IDS });
    const targets = [set[1], set[2], set[3], set[4]]; // SCP-02, 03, 04, 05
    for (const scp of targets) {
      const parsed = scp.body as any;
      for (const stmt of parsed.Statement) {
        const guard =
          stmt.Condition?.BoolIfExists?.["aws:PrincipalIsAWSService"];
        expect(guard).toBe("false");
      }
    }
  });
});

describe("SCP bypass regression — size budget", () => {
  it("every rewritten SCP body stays within the 5000-char soft limit", () => {
    const set = renderSet({
      approvedGuardrailIds: APPROVED_GUARDRAIL_IDS,
      platformAccountId: PLATFORM_ACCOUNT_ID,
      gatewayAdminWorkloadAccountIds: [WORKLOAD_ACCOUNT_ID],
      allowedToolTargetArns: ALLOWED_TOOL_TARGET_ARNS,
    });
    for (const scp of set) {
      expect(scp.bodyJson.length).toBeLessThanOrEqual(SCP_BODY_SOFT_LIMIT);
    }
  });
});

describe("SCP bypass regression — SCP-09 (Gateway mutation lockdown)", () => {
  function getScp09() {
    const set = renderSet({
      gatewayAdminWorkloadAccountIds: [WORKLOAD_ACCOUNT_ID],
    });
    const scp09 = set.find((s) => s.id === "scp-09")!;
    expect(scp09).toBeDefined();
    return scp09;
  }

  it("the exact ARN gate denies an empty principal", () => {
    // Bypass scenario: a malformed principal evaluation surfaces "" as the
    // aws:PrincipalArn value. ArnNotLike must still treat "" as not-like any
    // allowed admin ARN, so the Deny fires.
    const parsed = getScp09().body as any;
    const allowed: string[] =
      parsed.Statement[0].Condition.ArnNotEquals["aws:PrincipalArn"];
    expect(arnNotLikeFires(allowed, "")).toBe(true);
  });

  it("case-altered role forgeries fail the exact ARN gate", () => {
    // IAM ARNs are technically case-sensitive in string comparisons, but
    // ArnNotLike against the canonical spelling means a case-different forgery
    // (e.g. "AGENTICAI-d03-GATEWAYADMIN") is NOT a match → Deny fires.
    const parsed = getScp09().body as any;
    const allowed: string[] =
      parsed.Statement[0].Condition.ArnNotEquals["aws:PrincipalArn"];
    const forged = `arn:aws:iam::${WORKLOAD_ACCOUNT_ID}:role/AGENTICAI-d03-nonprod-GATEWAYADMIN`;
    expect(arnNotLikeFires(allowed, forged)).toBe(true);
  });

  it("direct AWS-service principals preserve the business service guard", () => {
    // AgentCore Gateway may be acted on internally by an AWS service
    // principal. Lambda execution-role calls instead use the ordinary role
    // ARN/RoleId controls; they are not direct AWS-service principal calls.
    // The
    // PrincipalIsAWSService=false guard prevents the Deny from firing.
    const parsed = getScp09().body as any;
    const stmt = parsed.Statement[0];
    expect(stmt.Condition.BoolIfExists["aws:PrincipalIsAWSService"]).toBe(
      "false",
    );
    // Defence-in-depth: the action list does not include any wildcard that
    // would sweep in unrelated Bedrock calls.
    const actions: string[] = stmt.Action;
    expect(actions.every((a) => a.startsWith("bedrock-agentcore:"))).toBe(true);
  });

  it("the approved assumed-role context uses its IAM role ARN and live entity ID", () => {
    const parsed = getScp09().body as any;
    const role = authorityFixture({
      governedAccountIds: [WORKLOAD_ACCOUNT_ID],
    }).roles.find((candidate) => candidate.purposes.includes("gateway-admin"))!;
    const context = {
      "aws:PrincipalArn": role.arn,
      "aws:userid": `${role.roleId}:session-abc123`,
      "aws:PrincipalIsAWSService": "false",
    };
    expect(principalGateDenies(parsed.Statement, "bedrock-agentcore:UpdateGateway", context)).toBe(false);
    expect(principalGateDenies(parsed.Statement, "bedrock-agentcore:CreateGateway", context)).toBe(false);
    expect(principalGateDenies(parsed.Statement, "bedrock-agentcore:UpdateGateway", {
      ...context,
      "aws:PrincipalArn": `arn:aws:sts::${WORKLOAD_ACCOUNT_ID}:assumed-role/AgenticAI-D03-nonprod-GatewayAdmin/session-abc123`,
    })).toBe(true);
  });

  it.each(["bedrock-agentcore:CreateGateway", "bedrock-agentcore:UpdateGateway"])(
    "same-name recreation, lookalikes and missing entity context cannot call %s",
    (action) => {
      const parsed = getScp09().body as any;
      const role = authorityFixture({
        governedAccountIds: [WORKLOAD_ACCOUNT_ID],
      }).roles.find((candidate) => candidate.purposes.includes("gateway-admin"))!;
      const approved = {
        "aws:PrincipalArn": role.arn,
        "aws:userid": `${role.roleId}:session`,
        "aws:PrincipalIsAWSService": "false",
      };
      const hostileContexts: Record<string, string>[] = [
        { ...approved, "aws:userid": "AROA99999999999999999:session" },
        { ...approved, "aws:PrincipalArn": `${role.arn}Lookalike` },
        { ...approved, "aws:PrincipalArn": role.arn.replace(WORKLOAD_ACCOUNT_ID, "555555555555") },
        { "aws:PrincipalArn": role.arn, "aws:PrincipalIsAWSService": "false" },
        { "aws:userid": `${role.roleId}:session`, "aws:PrincipalIsAWSService": "false" },
      ];
      for (const hostile of hostileContexts) {
        expect(principalGateDenies(parsed.Statement, action, hostile)).toBe(true);
      }
      expect(parsed.Statement.every((statement: any) =>
        !(statement.Condition.ArnNotEquals && statement.Condition.StringNotLike),
      )).toBe(true);
    },
  );

  it("refuses the original wildcard-only account configuration", () => {
    expect(() => renderSet({
      gatewayAdminWorkloadAccountIds: [WORKLOAD_ACCOUNT_ID],
      protectedAuthorityManifest: undefined,
    })).toThrow(/protectedAuthorityManifest/i);
  });
});

describe("SCP bypass regression — SCP-10 (Tool-invoke allow-list)", () => {
  function getScp10() {
    const set = renderSet({
      platformAccountId: PLATFORM_ACCOUNT_ID,
      gatewayAdminWorkloadAccountIds: [WORKLOAD_ACCOUNT_ID],
      allowedToolTargetArns: ALLOWED_TOOL_TARGET_ARNS,
    });
    const scp10 = set.find((s) => s.id === "scp-10")!;
    expect(scp10).toBeDefined();
    return scp10;
  }

  it("runtime-role invoking a catalogued Lambda is NOT denied (NotResource exempts it)", () => {
    const parsed = getScp10().body as any;
    const stmt = parsed.Statement[0];
    const notResource: string[] = stmt.NotResource;
    const runtimePrincipalPatterns: string[] =
      stmt.Condition.ArnLike["aws:PrincipalArn"];

    const runtimeSession =
      "arn:aws:sts::333333333333:assumed-role/AgenticAI-D03-myapp-runtime/session-1";
    const cataloguedTarget = ALLOWED_TOOL_TARGET_ARNS[0];

    // Principal matches the runtime-role ArnLike condition …
    expect(arnLikeFires(runtimePrincipalPatterns, runtimeSession)).toBe(true);
    // … but the resource IS on the NotResource list, so the Deny does not
    // fire. Simulate this: the Deny applies only when the resource is NOT in
    // the NotResource list.
    const resourceTriggersDeny = !notResource.includes(cataloguedTarget);
    expect(resourceTriggersDeny).toBe(false);
  });

  it("runtime-role invoking a non-catalogued Lambda IS denied", () => {
    const parsed = getScp10().body as any;
    const stmt = parsed.Statement[0];
    const notResource: string[] = stmt.NotResource;
    const runtimePrincipalPatterns: string[] =
      stmt.Condition.ArnLike["aws:PrincipalArn"];

    const runtimeSession =
      "arn:aws:sts::333333333333:assumed-role/AgenticAI-D03-myapp-runtime/session-1";
    const rogueTarget =
      "arn:aws:lambda:us-west-2:333333333333:function:exfiltrate-to-attacker";

    // Principal matches the runtime-role guard …
    expect(arnLikeFires(runtimePrincipalPatterns, runtimeSession)).toBe(true);
    // … and the resource is NOT on the NotResource list → Deny fires.
    const resourceTriggersDeny = !notResource.includes(rogueTarget);
    expect(resourceTriggersDeny).toBe(true);

    // Non-runtime principal (pipeline role) invoking the same rogue target
    // should NOT be self-denied — the ArnLike narrows to runtime roles only.
    const pipelineRole =
      "arn:aws:iam::333333333333:role/AgenticAI-PlatformPipelineRole";
    expect(arnLikeFires(runtimePrincipalPatterns, pipelineRole)).toBe(false);
  });
});

/**
 * IAM evaluation model for the tenant-tag guard (SCP-14).
 *
 * A request is an action, a resource and the context keys IAM would hold for
 * it; a multi-valued key (`aws:TagKeys`) is a list. The model follows the IAM
 * User Guide for the operators the guard uses:
 *   - `StringEquals` holds only for a key that is present and equal;
 *   - `StringNotEquals` holds for a key that is absent, and against a policy
 *     variable that has no value ("Policy variables with no value");
 *   - `Null` tests whether the key is present;
 *   - `ForAnyValue:StringEquals`, `ForAnyValue:StringEqualsIgnoreCase` and
 *     `ForAnyValue:StringLike` hold when one value of the key matches, and
 *     never for an absent key. `StringLike` is case sensitive: `*` is any
 *     run of characters and `?` exactly one;
 *   - `ForAllValues:StringNotEquals` holds when no value of the key is
 *     listed, and for an absent key.
 * A policy variable in a condition value stands for the value of the context
 * key it names: `${aws:PrincipalTag/tenant-id}` for the principal's tag, and
 * `${aws:ResourceTag/tenant-id}` for the tag the resource carries. The second
 * was measured (2026-11-30, with a tag key of its own): a request that sends
 * the value the resource carries is let through under `StringNotEquals` and
 * refused under `StringEquals`, and its twin the other way round.
 * The name of a context key is read in any spelling: `aws:RequestTag/tenant-id`
 * is the request tag `Tenant-Id` too ("AWS global condition context keys").
 * The values of `aws:TagKeys` are compared as they are written.
 * A request that holds one tag in two spellings gives IAM two values for one
 * key. The same guide says that the condition matches one spelling or the
 * other, "but not both", and not which. With one value in both there is
 * nothing to choose. With two values it was measured (2026-11-30): IAM reads
 * the spelling that is not the policy's, for the tag of a request (a tag
 * request on a Runtime and on a Gateway, the create of a Gateway) and for the
 * tag of a resource that carries both. The model reads it that way. Three
 * spellings, and two of which neither is the policy's, were sent in the
 * fourth measurement and refused, with one value and with two. A live answer
 * names no statement, so which value IAM reads there is still not known.
 * There the model reads the request once for each value it could be, and
 * answers with the statements that refuse it whichever is read
 * (`refusedBy`), or with those that refuse it under some reading
 * (`refusedUnderSomeReading`). Asked for the one value of such a key,
 * `contextValue` still throws.
 * A statement applies when one of its resources covers the request's: `*` is
 * any run of characters and `?` exactly one. A family taken literally
 * (`.../runtime/*`) is a resource like any other string: a pattern that ends
 * in `*` covers it, a pattern that asks for two characters does not, and `*`
 * alone covers everything.
 * It says what the statements mean. It does not say which keys a service
 * puts into a request, nor which resource it names. That was measured
 * (2026-11-30), and three builders hold it:
 *   - `createOf`, the create of a Runtime or of a Gateway: the create action
 *     and, for its tags, a tag request, both on the family taken literally,
 *     the tag request with the request's tags as the resource's own;
 *   - `endpointCreateOf`, the create of a Runtime endpoint with tags: two
 *     tag requests, one on the Runtime's own ARN and one on the endpoints of
 *     that Runtime taken literally;
 *   - `harnessCreateOf`, the create of a harness: the create action on
 *     `harness/*` and the create of the Runtime the harness manages, which
 *     the service makes with the caller's permissions and the request's tags.
 * What a request holds as the resource's tag is what authorization sees, and
 * that can lag behind the tag store (measured, 2026-11-30): for some minutes
 * after a tenant is assigned to a Runtime or Gateway that named none, a
 * request can still be answered for a resource without the tag. The model
 * says what the statements answer in each of the two states. The cases of
 * the fourth measurement's series hold both.
 * The case table holds the single requests. The IAM policy simulator answers
 * most of them (tests/bootstrap, on request): it takes no request that holds
 * a tag key in two spellings, and it matches no create action against a
 * family.
 */
type GuardRequest = {
  readonly action: string;
  readonly resource: string;
  readonly context: Readonly<Record<string, string | readonly string[]>>;
};
type GuardStatement = {
  readonly Sid: string;
  readonly Effect: string;
  readonly Action: string | readonly string[];
  readonly Resource: string | readonly string[];
  readonly Condition?: Readonly<Record<string, Readonly<Record<string, string | readonly string[]>>>>;
};

/**
 * Which value is read for a key that the request holds in two spellings with two values. Measured: the value under
 * the spelling that is not the policy's. The other reading is kept so that a test can say what it would answer.
 */
type Spelling = "the other" | "the policy's";

/**
 * For a key whose reading was not measured (three spellings, or two of which neither is the policy's, with more than
 * one value): the value it is read as, by the name of the key in lower case.
 */
type Chosen = ReadonlyMap<string, string | readonly string[]>;

/**
 * The value of a context key, whose name IAM reads in any spelling. Undefined when the request does not hold it. For a
 * key held in two spellings: the one value they share, or else the value under the spelling that is asked for. For a
 * key whose reading was not measured: the value that was chosen for it, and an error when none was.
 */
function contextValue(
  context: GuardRequest["context"],
  key: string,
  spelling: Spelling = "the other",
  chosen?: Chosen,
): string | readonly string[] | undefined {
  const held = Object.entries(context).filter(([name]) => name.toLowerCase() === key.toLowerCase());
  if (held.length <= 1) return held[0]?.[1];
  if (new Set(held.map(([, value]) => JSON.stringify(value))).size === 1) return held[0][1];
  const asThePolicySpells = held.filter(([name]) => name === key);
  if (held.length !== 2 || asThePolicySpells.length !== 1) {
    const value = chosen?.get(key.toLowerCase());
    if (value === undefined) {
      throw new Error(
        `The request holds ${key} in ${held.length} spellings, of which ${asThePolicySpells.length} is the policy's; which value IAM reads there was not measured.`,
      );
    }
    return value;
  }
  return spelling === "the policy's" ? asThePolicySpells[0][1] : held.find(([name]) => name !== key)![1];
}

/** The keys a request holds in two spellings with two values, in lower case. */
function heldInTwoSpellings(context: GuardRequest["context"]): string[] {
  const values = new Map<string, Set<string>>();
  for (const [name, value] of Object.entries(context)) {
    const key = name.toLowerCase();
    values.set(key, (values.get(key) ?? new Set<string>()).add(JSON.stringify(value)));
  }
  return [...values].filter(([, held]) => held.size > 1).map(([key]) => key);
}

/**
 * Every way to read the keys that a request holds in more than one spelling with more than one value: one of its
 * values for each such key, in every combination. One entry that chooses nothing for a request that holds no such
 * key. A choice is looked at only where the reading was not measured, so for a key in two spellings of which one is
 * the policy's every entry reads the same.
 */
function readingsOf(context: GuardRequest["context"]): Chosen[] {
  let readings: Map<string, string | readonly string[]>[] = [new Map()];
  for (const key of heldInTwoSpellings(context)) {
    const values = Object.entries(context)
      .filter(([name]) => name.toLowerCase() === key)
      .map(([, value]) => value)
      .filter((value, index, all) => all.findIndex((other) => JSON.stringify(other) === JSON.stringify(value)) === index);
    readings = readings.flatMap((reading) => values.map((value) => new Map(reading).set(key, value)));
  }
  return readings;
}

/** A policy value with its variables resolved, or undefined when one of them has no value. */
function resolvedValue(value: string, context: GuardRequest["context"], spelling: Spelling = "the other", chosen?: Chosen): string | undefined {
  let missing = false;
  const text = value.replace(/\$\{([^}]+)\}/g, (_match, key: string) => {
    const actual = contextValue(context, key, spelling, chosen);
    if (typeof actual !== "string") {
      missing = true;
      return "";
    }
    return actual;
  });
  return missing ? undefined : text;
}

function conditionHolds(
  operator: string,
  key: string,
  raw: string | readonly string[],
  context: GuardRequest["context"],
  spelling: Spelling = "the other",
  chosen?: Chosen,
): boolean {
  const actual = contextValue(context, key, spelling, chosen);
  const expected = [raw].flat().map((value) => resolvedValue(value, context, spelling, chosen));
  const anySpelling = expected.map((value) => value?.toLowerCase());
  switch (operator) {
    case "StringEquals":
      return typeof actual === "string" && expected.includes(actual);
    case "StringNotEquals":
      return typeof actual !== "string" || expected.every((value) => value === undefined || value !== actual);
    case "Null":
      return raw === "true" ? actual === undefined : actual !== undefined;
    case "ForAnyValue:StringEquals":
      return actual !== undefined && [actual].flat().some((value) => expected.includes(value));
    case "ForAnyValue:StringEqualsIgnoreCase":
      return actual !== undefined && [actual].flat().some((value) => anySpelling.includes(value.toLowerCase()));
    case "ForAnyValue:StringLike":
      // Case sensitive, with IAM's two wildcards: the matching of a resource pattern.
      return (
        actual !== undefined &&
        [actual].flat().some((value) => expected.some((pattern) => pattern !== undefined && arnLikeMatch(pattern, value)))
      );
    case "ForAllValues:StringNotEquals":
      return actual === undefined || [actual].flat().every((value) => !expected.includes(value));
    default:
      throw new Error(`Unexpected operator in the tenant-tag guard: ${operator}`);
  }
}

/**
 * The Sids of the Deny statements that refuse the request when a key in two spellings is read under one of them, and a
 * key whose reading was not measured as it was chosen.
 */
function refusedByReading(statements: readonly GuardStatement[], request: GuardRequest, spelling: Spelling, chosen?: Chosen): string[] {
  return statements
    .filter(
      (statement) =>
        statement.Effect === "Deny" &&
        [statement.Action].flat().some((action) => arnLikeMatch(action, request.action)) &&
        [statement.Resource].flat().some((resource) => arnLikeMatch(resource, request.resource)) &&
        Object.entries(statement.Condition ?? {}).every(([operator, keys]) =>
          Object.entries(keys).every(([key, raw]) => conditionHolds(operator, key, raw, request.context, spelling, chosen)),
        ),
    )
    .map((statement) => statement.Sid);
}

/** What the statements answer under each way to read a key whose reading was not measured: one answer for most requests. */
function answersOf(statements: readonly GuardStatement[], request: GuardRequest): string[][] {
  return readingsOf(request.context).map((chosen) => refusedByReading(statements, request, "the other", chosen));
}

/**
 * The Sids of the Deny statements that refuse the request, in the order of the policy. Empty: the guard lets it pass.
 * A tag held in two spellings with two values is read as it was measured: from the spelling that is not the policy's.
 * Where the reading was not measured, these are the statements that refuse the request whichever value is read.
 */
function refusedBy(statements: readonly GuardStatement[], request: GuardRequest): string[] {
  const answers = answersOf(statements, request);
  if (answers.length === 1) return answers[0];
  return answers[0].filter((sid) => answers.every((answer) => answer.includes(sid)));
}

/**
 * The Sids of the Deny statements that refuse the request under some reading of a key whose reading was not measured,
 * in the order of the policy. For every other request it is what `refusedBy` answers.
 */
function refusedUnderSomeReading(statements: readonly GuardStatement[], request: GuardRequest): string[] {
  const answers = answersOf(statements, request);
  return statements.map((statement) => statement.Sid).filter((sid) => answers.some((answer) => answer.includes(sid)));
}

/**
 * The requests the guard is held to: one table, read here by the model above
 * and, on request, by the IAM policy simulator
 * (tests/bootstrap/test_tenant_tag_guard_simulation.py), so the model and IAM
 * answer the same questions. A case is one request as IAM authorizes it. A
 * create of a Runtime or a Gateway is two of them, both on the family taken
 * literally: the create action, and a tag request for its tags. The create
 * of a Runtime endpoint with tags is two tag requests.
 */
type GuardCase = {
  readonly name: string;
  readonly action: string;
  /** Which of the table's resources the request is on. */
  readonly on: string;
  /** The tenant tag of whoever sends the request; null for a principal without one. */
  readonly principal: string | null;
  /**
   * The tenant tag the resource carries; null when it carries none, and the empty text when the tag is there with an
   * empty value. For the tag request of a create, the tenant the request names: the service sends the request's tags
   * as the resource's own. In a case of the fourth measurement's series it is the tag as authorization sees it: null
   * while a tag that was just assigned is not yet seen.
   */
  readonly resource: string | null;
  /**
   * The tenant tags the resource carries as they are spelled, where one value does not say it: the tag request of a
   * create in two spellings carries both as the resource's own. It stands in the place of `resource`.
   */
  readonly carries?: Readonly<Record<string, string>>;
  /** The tags of a tag or create request. */
  readonly tags?: Readonly<Record<string, string>>;
  /** The tag keys of an untag request. */
  readonly keys?: readonly string[];
  /**
   * The Sids that deny the request, in the order of the policy. Where the request holds the tag in spellings whose
   * reading was not measured: the Sids that deny it whichever value is read.
   */
  readonly refusedBy: readonly string[];
  /**
   * The step of the live measurement that sent the request, on the cases that were added with one: the third
   * measurement for the 50 cases after the first 120, the fourth for the cases after those. Four cases that were
   * added with the fourth were first sent in the attachment run of 2026-12-01, and name that run and its step.
   */
  readonly measured?: string;
};
const GUARD_CASES = JSON.parse(
  fs.readFileSync(path.join(__dirname, "fixtures", "tenant-tag-guard-cases.json"), "utf8"),
) as {
  readonly schema: string;
  readonly description: string;
  readonly tagKey: string;
  readonly resources: Readonly<Record<string, string>>;
  readonly cases: readonly GuardCase[];
};

/** What IAM would hold for a case: the keys that are present, and no others. */
function requestOf(item: GuardCase): GuardRequest {
  const keys = item.keys ?? Object.keys(item.tags ?? {});
  const carried = item.carries ?? (item.resource === null ? {} : { [GUARD_CASES.tagKey]: item.resource });
  return {
    action: item.action,
    resource: GUARD_CASES.resources[item.on],
    context: {
      ...(item.principal === null ? {} : { [`aws:PrincipalTag/${GUARD_CASES.tagKey}`]: item.principal }),
      ...Object.fromEntries(Object.entries(carried).map(([key, value]) => [`aws:ResourceTag/${key}`, value])),
      ...(keys.length > 0 ? { "aws:TagKeys": keys } : {}),
      ...Object.fromEntries(Object.entries(item.tags ?? {}).map(([key, value]) => [`aws:RequestTag/${key}`, value])),
    },
  };
}

const TAG = "bedrock-agentcore:TagResource";
const UNTAG = "bedrock-agentcore:UntagResource";
const PRINCIPAL_TAG = "aws:PrincipalTag/tenant-id";
const RESOURCE_TAG = "aws:ResourceTag/tenant-id";
const REQUEST_TAG = "aws:RequestTag/tenant-id";

/** A request that sets the tenant tag: on a tag request, or on a create. */
function setsTenant(
  action: string,
  resource: string,
  value: string,
  who: { principal?: string; carries?: string } = {},
): GuardRequest {
  return {
    action,
    resource,
    context: {
      ...(who.principal === undefined ? {} : { [PRINCIPAL_TAG]: who.principal }),
      ...(who.carries === undefined ? {} : { [RESOURCE_TAG]: who.carries }),
      "aws:TagKeys": ["tenant-id"],
      [REQUEST_TAG]: value,
    },
  };
}

/** A request that removes the tenant tag. */
function removesTenant(resource: string, who: { principal?: string; carries?: string } = {}): GuardRequest {
  return {
    action: UNTAG,
    resource,
    context: {
      ...(who.principal === undefined ? {} : { [PRINCIPAL_TAG]: who.principal }),
      ...(who.carries === undefined ? {} : { [RESOURCE_TAG]: who.carries }),
      "aws:TagKeys": ["tenant-id"],
    },
  };
}

/** The context keys of a request's tags, as tags of the request or of the resource. */
function tagsAs(kind: "RequestTag" | "ResourceTag", tags: Readonly<Record<string, string>> | undefined): Record<string, string> {
  return Object.fromEntries(Object.entries(tags ?? {}).map(([key, value]) => [`aws:${kind}/${key}`, value]));
}

/** A tag request: by a principal, on a resource that carries some tags, with the tags and keys of a request. */
function tagRequest(
  resource: string,
  carried: Readonly<Record<string, string>> | undefined,
  tags: Readonly<Record<string, string>>,
  principal?: string,
): GuardRequest {
  return {
    action: TAG,
    resource,
    context: {
      ...(principal === undefined ? {} : { [PRINCIPAL_TAG]: principal }),
      ...tagsAs("ResourceTag", carried),
      "aws:TagKeys": Object.keys(tags),
      ...tagsAs("RequestTag", tags),
    },
  };
}

/**
 * A create as Amazon Bedrock AgentCore was measured to authorize it (2026-11-30, a Runtime and a Gateway): the create
 * action on the family taken literally and, when the request carries tags, a tag request on the same string that
 * carries those tags as the resource's own. The live call is refused when one of the two is.
 */
function createOf(action: string, family: string, tags?: Readonly<Record<string, string>>, principal?: string): GuardRequest[] {
  const who: Record<string, string> = principal === undefined ? {} : { [PRINCIPAL_TAG]: principal };
  const keys = Object.keys(tags ?? {});
  const named: Record<string, readonly string[]> = keys.length > 0 ? { "aws:TagKeys": keys } : {};
  const create: GuardRequest = { action, resource: family, context: { ...who, ...named, ...tagsAs("RequestTag", tags) } };
  if (keys.length === 0) return [create];
  return [create, tagRequest(family, tags, tags!, principal)];
}

/**
 * The create of a Runtime endpoint with tags, as it was measured (2026-11-30): two tag requests, both with the
 * request's tags and keys.
 *   - One on the Runtime's own ARN. As the resource's tenant tag it carries the tag the Runtime carries and, where the
 *     Runtime carries none, the tag the request asks for.
 *   - One on the endpoints of that Runtime taken literally (`<the Runtime's ARN>/runtime-endpoint/*`), which carries
 *     the request's tags as the resource's own, and not the Runtime's.
 * The live call is refused when one of the two is. The create action itself is named by no statement of the guard.
 * `carries` is the Runtime's tenant tag; a Runtime that names none was measured with the tag in one spelling.
 */
function endpointCreateOf(
  runtime: string,
  carries: string | undefined,
  tags: Readonly<Record<string, string>>,
  principal?: string,
): GuardRequest[] {
  const asked = Object.fromEntries(Object.entries(tags).filter(([key]) => key.toLowerCase() === "tenant-id"));
  return [
    tagRequest(runtime, carries === undefined ? asked : { "tenant-id": carries }, tags, principal),
    tagRequest(`${runtime}/runtime-endpoint/*`, tags, tags, principal),
  ];
}

/**
 * The create of a harness, as it was measured (2026-11-30): the create action on `harness/*` taken literally (a
 * refusal names it) and, once it is answered, the create of the Runtime the harness manages, which the service makes
 * with the caller's permissions and the tags of the request. The live call is refused, or the harness fails, when one
 * of them is.
 */
function harnessCreateOf(
  harnessFamily: string,
  runtimeFamily: string,
  tags?: Readonly<Record<string, string>>,
  principal?: string,
): GuardRequest[] {
  const keys = Object.keys(tags ?? {});
  return [
    {
      action: "bedrock-agentcore:CreateHarness",
      resource: harnessFamily,
      context: {
        ...(principal === undefined ? {} : { [PRINCIPAL_TAG]: principal }),
        ...(keys.length > 0 ? { "aws:TagKeys": keys } : {}),
        ...tagsAs("RequestTag", tags),
      },
    },
    ...createOf("bedrock-agentcore:CreateAgentRuntime", runtimeFamily, tags, principal),
  ];
}

/** The Sids that refuse one of the requests a live call consists of, in the order of the policy. */
function refusedByAny(statements: readonly GuardStatement[], requests: readonly GuardRequest[]): string[] {
  const refused = new Set(requests.flatMap((request) => refusedBy(statements, request)));
  return statements.map((statement) => statement.Sid).filter((sid) => refused.has(sid));
}

/** Every spelling of a key: each of its letters in lower and in upper case. */
function spellingsOf(key: string): string[] {
  return [...key].reduce<string[]>(
    (spelled, character) =>
      /[A-Za-z]/.test(character)
        ? spelled.flatMap((start) => [start + character.toLowerCase(), start + character.toUpperCase()])
        : spelled.map((start) => start + character),
    [""],
  );
}

/** A list of statements as the policy document AWS Organizations counts: no white space. */
function asPolicy(statements: readonly GuardStatement[]): string {
  return JSON.stringify({ Version: "2012-10-17", Statement: statements });
}

const sha256 = (text: string): string => createHash("sha256").update(text).digest("hex");

describe("SCP-14 tenant-tag guard: who may change a tenant tag", () => {
  const guard = tenantTagGuardStatements() as unknown as GuardStatement[];
  const sids = guard.map((statement) => statement.Sid);
  const cases = GUARD_CASES.cases;
  const [STAYS, OWN_VALUE, TENANT_PRINCIPAL_ONLY, ONE_SPELLING, SET_IN_ONE_SPELLING, NO_CLAIM, CREATES_OWN] = TENANT_TAG_GUARD_RESOURCE_SIDS;
  const [NAMES_OWN, KEEPS_TAG] = TENANT_TAG_GUARD_PRINCIPAL_SIDS;
  const [CREATE_RUNTIME, CREATE_HARNESS, CREATE_GATEWAY] = TENANT_TAG_GUARD_CREATE_ACTIONS;
  const A = "tenant-a";
  const B = "tenant-b";
  const RUNTIME = GUARD_CASES.resources.runtime;
  const GATEWAY = GUARD_CASES.resources.gateway;
  const RUNTIME_FAMILY = GUARD_CASES.resources["runtime-family"];
  const GATEWAY_FAMILY = GUARD_CASES.resources["gateway-family"];
  const ENDPOINT_FAMILY = GUARD_CASES.resources["runtime-endpoint-family"];
  /** A Runtime endpoint that exists, by its own ARN. */
  const ENDPOINT = GUARD_CASES.resources["runtime-endpoint"];
  const HARNESS_FAMILY = GUARD_CASES.resources["harness-family"];
  /**
   * Where a create was measured to be authorized: on the family taken literally, by the name the case table gives it.
   * A harness's create is asked about on every resource in the table; its refusal was measured to name `harness/*`.
   */
  const FAMILY_OF: Readonly<Record<string, string>> = { [CREATE_RUNTIME]: "runtime-family", [CREATE_GATEWAY]: "gateway-family" };
  const MEASURED_CREATES: readonly (readonly [string, string])[] = [
    [CREATE_RUNTIME, RUNTIME_FAMILY],
    [CREATE_GATEWAY, GATEWAY_FAMILY],
  ];
  /** A case on the family that the create of a Runtime or of a Gateway names: the create action, or the tag request of its tags. */
  const onACreateFamily = (item: GuardCase): boolean => Object.values(FAMILY_OF).includes(item.on);
  /** The tenant tags of a case's request as they are spelled: one entry, or two when it holds two spellings. */
  const tenantTagsOf = (item: GuardCase): [string, string][] =>
    Object.entries(item.tags ?? {}).filter(([key]) => key.toLowerCase() === GUARD_CASES.tagKey);
  /** The guard without some of its statements: what a request would meet if they were not there. */
  const without = (...left: string[]): GuardStatement[] => guard.filter((statement) => !left.includes(statement.Sid));
  /** A statement without the condition that leaves out a tag request whose tenant is the one the resource carries. */
  const withoutTheExemption = (statement: GuardStatement): GuardStatement => {
    const condition = JSON.parse(JSON.stringify(statement.Condition)) as Record<string, Record<string, string | string[]>>;
    if (condition.StringNotEquals !== undefined) {
      delete condition.StringNotEquals[REQUEST_TAG];
      if (Object.keys(condition.StringNotEquals).length === 0) delete condition.StringNotEquals;
    }
    return { ...statement, Condition: condition };
  };
  /**
   * The guard as it was measured the third time: the ten statements, with the claim statement on the tag request
   * alone. Where authorization sees no tenant tag on a Runtime or Gateway, no statement of this form names an untag
   * request by a tenant principal. The fourth measurement saw a principal of another tenant remove a tag that had just
   * been assigned that way, and then measured the guard as it is, with the removal named in the claim statement.
   */
  const THIRD_MEASURED: GuardStatement[] = guard.map((statement) => (statement.Sid === NO_CLAIM ? { ...statement, Action: TAG } : statement));
  /**
   * The guard as it was measured first (commit 4b082b8): nine statements, the first and the third on the whole family
   * and without that condition. They refused the tagged create of every principal without a tenant tag.
   */
  const FIRST_MEASURED: GuardStatement[] = THIRD_MEASURED.filter((statement) => statement.Sid !== SET_IN_ONE_SPELLING).map((statement) =>
    [STAYS, TENANT_PRINCIPAL_ONLY].includes(statement.Sid) ? withoutTheExemption(statement) : statement,
  );
  /**
   * The guard as it was measured the second time (commits 1781bd7 to dc8da49): the same nine, the first and the third
   * on ids of two characters or more. They refused a Runtime endpoint with the tag for a principal without a tenant
   * tag, and no statement saw a request that holds the tag in two spellings.
   */
  const SECOND_MEASURED: GuardStatement[] = FIRST_MEASURED.map((statement) =>
    [STAYS, TENANT_PRINCIPAL_ONLY].includes(statement.Sid) ? { ...statement, Resource: [...TENANT_TAG_GUARD_CLAIMABLE_RESOURCES] } : statement,
  );

  it.each(cases.map((item) => [item.name, item] as const))("%s", (_name, item) => {
    expect(GUARD_CASES.resources[item.on]).toBeDefined();
    expect(refusedBy(guard, requestOf(item))).toEqual(item.refusedBy);
  });

  it("holds a refusal for every statement and, beside every refusal, a request that passes", () => {
    expect(GUARD_CASES.tagKey).toBe("tenant-id");
    expect(GUARD_CASES.schema).toBe("agenticai.tenant-tag-guard-cases/1.3");
    expect(cases).toHaveLength(205);
    expect(new Set(cases.map((item) => item.name)).size).toBe(cases.length);
    for (const sid of sids) {
      expect(cases.some((item) => item.refusedBy.includes(sid))).toBe(true);
    }
    for (const item of cases) {
      // Only statements of the policy, in its order, each once.
      expect(item.refusedBy).toEqual(sids.filter((sid) => item.refusedBy.includes(sid)));
    }
    // The twin: the same action on the same kind of resource, let through.
    for (const refused of cases.filter((item) => item.refusedBy.length > 0)) {
      expect(
        cases.filter((item) => item.refusedBy.length === 0 && item.action === refused.action && item.on === refused.on),
      ).not.toEqual([]);
    }
    // Every action the guard names is asked about, and so are actions it must leave alone.
    const named = new Set(guard.flatMap((statement) => [statement.Action].flat()));
    for (const action of named) expect(cases.some((item) => item.action === action)).toBe(true);
    expect(cases.filter((item) => !named.has(item.action)).length).toBeGreaterThanOrEqual(4);
    // A create is asked about in two places: on every resource, where the create statement and the statement about
    // the spelling of a tag that is set stand, and on the family taken literally, where a Runtime's and a Gateway's
    // create were measured to be authorized. A harness's create is asked about on every resource only. Nothing but a
    // create is asked about on every resource.
    expect(GUARD_CASES.resources.any).toBe("*");
    expect(RUNTIME_FAMILY).toMatch(/:runtime\/\*$/);
    expect(GATEWAY_FAMILY).toMatch(/:gateway\/\*$/);
    expect(HARNESS_FAMILY).toMatch(/:harness\/\*$/);
    // The endpoints of the table's Runtime, taken literally, and one of them that exists, by its own ARN.
    expect(ENDPOINT_FAMILY).toBe(`${RUNTIME}/runtime-endpoint/*`);
    expect(ENDPOINT).toMatch(/\/runtime-endpoint\/[A-Za-z][A-Za-z0-9_]*$/);
    expect(ENDPOINT.startsWith(`${RUNTIME}/runtime-endpoint/`)).toBe(true);
    for (const item of cases) {
      const create = TENANT_TAG_GUARD_CREATE_ACTIONS.includes(item.action);
      if (item.on === "any") expect(`${item.name}: ${create}`).toBe(`${item.name}: true`);
      if (create) expect(["any", FAMILY_OF[item.action]]).toContain(item.on);
    }
    expect(cases.filter((item) => item.action === CREATE_HARNESS).map((item) => item.on)).toEqual(["any", "any", "any", "any", "any"]);
    // Each half of a create is asked about on each family: the create action, which carries no resource tag, and the
    // tag request, which carries the tenant it asks for as the resource's own (null when it names no tenant). A tag
    // request that names the tag in two spellings carries both, as they are spelled.
    for (const [action, family] of Object.entries(FAMILY_OF)) {
      const halves = cases.filter((item) => item.on === family);
      expect(new Set(halves.map((item) => item.action))).toEqual(new Set([action, TAG]));
      for (const item of halves.filter((half) => half.action === action)) {
        expect(item.resource).toBeNull();
        expect(item.carries).toBeUndefined();
      }
      for (const item of halves.filter((half) => half.action === TAG)) {
        const asked = tenantTagsOf(item);
        if (asked.length > 1) {
          expect(item.carries).toEqual(Object.fromEntries(asked));
          expect(item.resource).toBeNull();
        } else {
          expect(item.carries).toBeUndefined();
          expect(`${item.name}: ${item.resource}`).toBe(`${item.name}: ${asked[0]?.[1] ?? null}`);
        }
      }
      // Both kinds of principal send each half.
      for (const half of [action, TAG]) {
        expect(new Set(halves.filter((item) => item.action === half).map((item) => item.principal === null))).toEqual(new Set([true, false]));
      }
    }
    // Only such a tag request says what the resource carries tag by tag.
    expect(cases.filter((item) => item.carries !== undefined).map((item) => `${item.action} on ${item.on}`)).toEqual([
      `${TAG} on gateway-family`,
      `${TAG} on gateway-family`,
    ]);
    // The endpoints of a Runtime, taken literally, are asked about as the tag request an endpoint's create makes
    // there, which carries the tenant the request names as the resource's own.
    const endpoints = cases.filter((item) => item.on === "runtime-endpoint-family");
    expect(endpoints).toHaveLength(5);
    for (const item of endpoints) {
      expect(item.action).toBe(TAG);
      expect(`${item.name}: ${item.resource}`).toBe(`${item.name}: ${tenantTagsOf(item)[0]?.[1] ?? null}`);
    }
    expect(new Set(endpoints.map((item) => item.refusedBy.length > 0))).toEqual(new Set([true, false]));
    // The 120 cases the file held first name no step. The 50 that were added with the third live measurement name the
    // step that sent the request.
    expect(cases.slice(0, 120).filter((item) => item.measured !== undefined)).toEqual([]);
    for (const item of cases.slice(120, 170)) expect(`${item.name}: ${item.measured}`).toMatch(/: [A-Z]{1,2}\d{1,2}(, [A-Z]{1,2}\d{1,2})*$/);
    // The 35 that were added with the fourth name a step. For 31 it is that measurement's: the series that sent the
    // request (seven series of untag requests: 1 and 2 after a create, 3 to 7 after an assignment), or a step of the rest
    // of that measurement (CS: three spellings, and two neither of which is the policy's; CE: an endpoint that exists;
    // CV: a tag with an empty value). For four it is the attachment run's, which sent them first.
    const fourth = cases.slice(170);
    expect(fourth).toHaveLength(35);
    for (const item of fourth) {
      expect(`${item.name}: ${item.measured}`).toMatch(/: (series [1-7](, [1-7])*|C[SEV][1-6]|attachment run: (series own|C10|CE7))$/);
    }
    expect(fourth.filter((item) => item.measured?.startsWith("series ")).map((item) => item.measured)).toEqual([
      ...["2", "2", "2", ...Array<string>(6).fill("3, 5, 7")].map((series) => `series ${series}`),
      ...["1", "1", "1", ...Array<string>(7).fill("4, 6")].map((series) => `series ${series}`),
    ]);
    expect(fourth.filter((item) => /^C[SEV]/.test(item.measured ?? "")).map((item) => item.measured)).toEqual([
      "CS1", "CS2", "CS3", "CS4", "CE1", "CE2", "CE3", "CE4", "CE5", "CE6", "CV1", "CV2",
    ]);
    // Four of them were sent in no measurement of 2026-11-30. The attachment run of 2026-12-01 sent them inside the
    // service control policy, each was answered as the statements say, and each names that run. Their answers are also
    // what the IAM policy simulator answered for these statements. The first two are the removal by a resource's own
    // tenant while a tag that was just assigned is not yet seen: the fourth measurement sent that tenant's own value at
    // such moments, which was refused, and the attachment run sent the removal itself in two series of its own (202
    // requests: 83 refused while the tag was not seen, 119 passed once it was). The third is the removal the claim
    // statement leaves to a principal without a tenant tag. The fourth is the twin that passes beside the two refused
    // removals on an endpoint.
    expect(fourth.filter((item) => item.measured?.startsWith("attachment run: ")).map((item) => [item.name, item.measured])).toEqual([
      ["the tenant a Runtime was just assigned to removes the tag, while authorization does not yet see it", "attachment run: series own"],
      ["the tenant a Gateway was just assigned to removes the tag, while authorization does not yet see it", "attachment run: series own"],
      ["a principal without a tenant removes the tenant tag of a Runtime that names none", "attachment run: C10"],
      ["the tenant of a Runtime endpoint removes its own tenant tag", "attachment run: CE7"],
    ]);
    // 35 cases hold a tag key in more than one spelling: every placement of two that was measured, each of the eight
    // patterns, and the four requests of the fourth measurement with three spellings or with two neither of which is
    // the policy's.
    expect(cases.filter((item) => tenantTagsOf(item).length > 1)).toHaveLength(35);
    expect(cases.filter((item) => tenantTagsOf(item).length > 1 && item.measured?.startsWith("CS"))).toHaveLength(4);
    // A tag that is there with an empty value is said with the empty text, and only the two cases that were sent say it.
    expect(cases.filter((item) => item.resource === "").map((item) => item.measured)).toEqual(["CV1", "CV2"]);
  });

  it("holds the statements of the three earlier measurements as they stood, each as the policy that was measured", () => {
    // The tests below say what a request met in an earlier form of the guard. Those forms are built from the guard, and
    // each is the policy that was measured, to the byte, by its length and its SHA-256 as one policy document without
    // white space (see the unit tests of the package for how such a figure is made). For the first two that is the
    // statements of `git show <commit>:packages/organizations/src/scps/scp-14-tenant-tag-guard.statements.json`. The
    // third was measured from a file before a commit held it.
    //
    // The guard as it is: what the fourth measurement measured, once it had found what the third form lets through.
    expect(asPolicy(guard)).toBe(scp14TenantTagGuard().bodyJson);
    expect(asPolicy(guard).length).toBe(3773);
    expect(sha256(asPolicy(guard))).toBe("6239521ee93db1abd5433be638885fa2448173186ae45b3c2fadee644641dcb8");
    // The first measurement: commit 4b082b8.
    expect(FIRST_MEASURED.map((statement) => statement.Sid)).toEqual(sids.filter((sid) => sid !== SET_IN_ONE_SPELLING));
    expect(asPolicy(FIRST_MEASURED).length).toBe(3155);
    expect(sha256(asPolicy(FIRST_MEASURED))).toBe("eb9c76e4593348311b2766fcf7ed22f4488158e97514b3fa9af05b2c2f92e741");
    // The second measurement: commit dc8da49, the form of commit 1781bd7.
    expect(SECOND_MEASURED.map((statement) => statement.Sid)).toEqual(sids.filter((sid) => sid !== SET_IN_ONE_SPELLING));
    expect(asPolicy(SECOND_MEASURED).length).toBe(3163);
    expect(sha256(asPolicy(SECOND_MEASURED))).toBe("cf7a2a5dd65959fd406541e3551761f8754eb6fbc183c53098f2fed10a9916e5");
    // The third measurement: the ten statements, with the claim statement on the tag request alone.
    expect(THIRD_MEASURED.map((statement) => statement.Sid)).toEqual(sids);
    expect(asPolicy(THIRD_MEASURED).length).toBe(3737);
    expect(sha256(asPolicy(THIRD_MEASURED))).toBe("6955f0728bb7c5cfca52753232e75342c888a8844aebb0f5eca0c408916e9bd9");
    // The third form and the guard differ in one action of the claim statement, and in nothing else.
    expect(guard.filter((statement, index) => JSON.stringify(statement) !== JSON.stringify(THIRD_MEASURED[index])).map((statement) => statement.Sid)).toEqual([NO_CLAIM]);
    const [claimedThen, claimsNow] = [THIRD_MEASURED, guard].map((form) => form.find((statement) => statement.Sid === NO_CLAIM)!);
    expect(claimedThen.Action).toBe(TAG);
    expect(claimsNow.Action).toEqual([TAG, UNTAG]);
    expect({ ...claimsNow, Action: TAG }).toEqual(claimedThen);
    expect(asPolicy(guard).length - asPolicy(THIRD_MEASURED).length).toBe(36);
    // The claim statement is the same in the first three forms.
    for (const form of [FIRST_MEASURED, SECOND_MEASURED]) expect(form.find((statement) => statement.Sid === NO_CLAIM)).toEqual(claimedThen);
    // The first three forms differ in the first and the third statement, and in the fifth, which the earlier two do
    // not hold. Every other statement is the same in all three.
    for (const sid of sids.filter((name) => ![STAYS, TENANT_PRINCIPAL_ONLY, SET_IN_ONE_SPELLING].includes(name))) {
      const third = THIRD_MEASURED.find((statement) => statement.Sid === sid);
      expect(FIRST_MEASURED.find((statement) => statement.Sid === sid)).toEqual(third);
      expect(SECOND_MEASURED.find((statement) => statement.Sid === sid)).toEqual(third);
    }
    for (const sid of [STAYS, TENANT_PRINCIPAL_ONLY]) {
      const [first, second, third, now] = [FIRST_MEASURED, SECOND_MEASURED, THIRD_MEASURED, guard].map((form) => form.find((statement) => statement.Sid === sid)!);
      expect(first.Resource).toEqual([...TENANT_TAG_GUARD_RESOURCES]);
      expect(second.Resource).toEqual([...TENANT_TAG_GUARD_CLAIMABLE_RESOURCES]);
      expect(third.Resource).toEqual([...TENANT_TAG_GUARD_RESOURCES]);
      expect(first.Condition).toEqual(second.Condition);
      expect(JSON.stringify(first.Condition)).not.toContain("${aws:ResourceTag/");
      expect(third.Condition!.StringNotEquals[REQUEST_TAG]).toBe("${aws:ResourceTag/tenant-id}");
      expect(now).toEqual(third);
    }
  });

  it("answers by kind of principal as the module says", () => {
    // The table of the module's header and of the operator guide, one row to a live call: a tag
    // request, or a create with the requests it was measured to consist of. Each cell is the
    // answer for a tenant principal (it carries tenant-a) and for a principal without a tenant
    // tag that the SCP binds. `null`: that principal cannot send the request (it has no tenant
    // of its own to name).
    // What a live call consists of: one request, or the requests of a create.
    type Row = readonly [string, (principal?: string) => GuardRequest[], boolean | null, boolean | null];
    const who = (principal?: string): Record<string, string> => (principal === undefined ? {} : { [PRINCIPAL_TAG]: principal });
    const on = (resource: string): Row[] => [
      ["set its own tenant again on one that names it", () => [setsTenant(TAG, resource, A, { principal: A, carries: A })], true, null],
      ["hand one that names its tenant to another tenant", () => [setsTenant(TAG, resource, B, { principal: A, carries: A })], false, null],
      ["change the tag of one that names another tenant", (principal) => [setsTenant(TAG, resource, A, { principal, carries: B })], false, false],
      ["send again the value that one of another tenant already has", (principal) => [setsTenant(TAG, resource, B, { principal, carries: B })], false, true],
      ["remove the tag of one that names its tenant", () => [removesTenant(resource, { principal: A, carries: A })], true, null],
      ["remove the tag of one that names another tenant", (principal) => [removesTenant(resource, { principal, carries: B })], false, false],
      ["give its own tenant to one that names none", () => [setsTenant(TAG, resource, A, { principal: A })], false, null],
      ["give another tenant to one that names none", (principal) => [setsTenant(TAG, resource, B, { principal })], false, true],
      // The removal the claim statement names since the fourth measurement. "Names none" is what authorization sees:
      // a resource without the tag, or one whose tag was just assigned and is not yet seen.
      ["remove the tag of one that names none", (principal) => [removesTenant(resource, { principal })], false, true],
      [
        "set other tags, whatever it names",
        (principal) => [{ action: TAG, resource, context: { ...who(principal), [RESOURCE_TAG]: B, "aws:TagKeys": ["team"], "aws:RequestTag/team": "travel" } }],
        true,
        true,
      ],
      [
        "name the tag under another spelling alone",
        (principal) => [{ action: TAG, resource, context: { ...who(principal), "aws:TagKeys": ["Tenant-Id"], "aws:RequestTag/Tenant-Id": principal ?? A } }],
        false,
        false,
      ],
      [
        "name the tag under another spelling beside the tag",
        (principal) => [tagRequest(resource, { "tenant-id": A }, { "tenant-id": A, "Tenant-Id": A }, principal)],
        false,
        false,
      ],
    ];
    // A Runtime's and a Gateway's create, as measured: the create action and the tag request, on the family.
    const creates = (action: string, family: string): Row[] => [
      ["create with its own tenant", () => createOf(action, family, { "tenant-id": A }, A), true, null],
      ["create with another tenant", (principal) => createOf(action, family, { "tenant-id": B }, principal), false, true],
      ["create with other tags only", (principal) => createOf(action, family, { team: "travel" }, principal), true, true],
      ["create without tags", (principal) => createOf(action, family, undefined, principal), true, true],
      ["create with the tag only under another spelling", (principal) => createOf(action, family, { "Tenant-Id": principal ?? A }, principal), false, false],
      [
        "create with the tag under another spelling beside the tag",
        (principal) => createOf(action, family, { "tenant-id": principal ?? A, "Tenant-Id": principal ?? A }, principal),
        false,
        false,
      ],
    ];
    // A harness's create, as measured: the create action on `harness/*`, and the create of the Runtime it manages.
    const harness: Row[] = [
      ["create a harness with its own tenant", () => harnessCreateOf(HARNESS_FAMILY, RUNTIME_FAMILY, { "tenant-id": A }, A), true, null],
      ["create a harness with another tenant", (principal) => harnessCreateOf(HARNESS_FAMILY, RUNTIME_FAMILY, { "tenant-id": B }, principal), false, true],
      ["create a harness without tags", (principal) => harnessCreateOf(HARNESS_FAMILY, RUNTIME_FAMILY, undefined, principal), true, true],
    ];
    // An endpoint's create with tags, as measured: a tag request on its Runtime and one on the Runtime's endpoints.
    const endpoint: Row[] = [
      ["create an endpoint with its own tenant on a Runtime that names it", () => endpointCreateOf(RUNTIME, A, { "tenant-id": A }, A), true, null],
      ["create an endpoint with the tenant its Runtime names", (principal) => endpointCreateOf(RUNTIME, B, { "tenant-id": B }, principal), false, true],
      ["create an endpoint with another tenant than its Runtime names", (principal) => endpointCreateOf(RUNTIME, B, { "tenant-id": A }, principal), false, false],
      [
        "create an endpoint with a tenant on a Runtime that names none",
        (principal) => endpointCreateOf(RUNTIME, undefined, { "tenant-id": principal ?? B }, principal),
        true,
        true,
      ],
      ["create an endpoint with another tenant on a Runtime that names none", () => endpointCreateOf(RUNTIME, undefined, { "tenant-id": B }, A), false, null],
      ["create an endpoint without the tenant tag", (principal) => endpointCreateOf(RUNTIME, B, { team: "travel" }, principal), true, true],
    ];
    const rows = [
      ...MEASURED_CREATES.flatMap(([action, family]) => creates(action, family)),
      ...harness,
      ...endpoint,
      ...on(RUNTIME),
      ...on(GATEWAY),
    ];
    expect(rows).toHaveLength(2 * 6 + 3 + 6 + 2 * 12);
    for (const [what, requests, tenantPrincipal, withoutTenant] of rows) {
      if (tenantPrincipal !== null) {
        expect(`${what}: ${refusedByAny(guard, requests(A)).length === 0}`).toBe(`${what}: ${tenantPrincipal}`);
      }
      if (withoutTenant !== null) {
        expect(`${what}: ${refusedByAny(guard, requests(undefined)).length === 0}`).toBe(`${what}: ${withoutTenant}`);
      }
    }
    // Where the two kinds differ: a principal without a tenant tag names any tenant on what is
    // new or names none, which is how tenants are assigned, and it may send again the value a
    // resource already has, which changes nothing. The claim statement does not bind it, so it
    // is not refused a removal where no tenant is named either.
    expect(rows.filter(([, , tenantPrincipal, withoutTenant]) => tenantPrincipal === false && withoutTenant === true).map(([what]) => what)).toEqual([
      "create with another tenant",
      "create with another tenant",
      "create a harness with another tenant",
      "create an endpoint with the tenant its Runtime names",
      "send again the value that one of another tenant already has",
      "give another tenant to one that names none",
      "remove the tag of one that names none",
      "send again the value that one of another tenant already has",
      "give another tenant to one that names none",
      "remove the tag of one that names none",
    ]);
    // The one row the form of the third measurement answered otherwise: there a tenant principal's removal met no
    // statement where none was named.
    for (const [what, requests, tenantPrincipal] of rows) {
      if (tenantPrincipal === null) continue;
      const before = refusedByAny(THIRD_MEASURED, requests(A)).length === 0;
      expect(`${what}: ${before}`).toBe(`${what}: ${what === "remove the tag of one that names none" ? true : tenantPrincipal}`);
    }
    for (const [what, requests, , withoutTenant] of rows) {
      if (withoutTenant !== null) expect(`${what}: ${refusedByAny(THIRD_MEASURED, requests(undefined)).length === 0}`).toBe(`${what}: ${withoutTenant}`);
    }
    // No row is allowed to a tenant principal and refused to a principal without a tenant.
    expect(rows.filter(([, , tenantPrincipal, withoutTenant]) => tenantPrincipal === true && withoutTenant === false)).toEqual([]);
  });

  it("refuses a tenant principal that creates a Runtime, a harness or a Gateway for another tenant", () => {
    expect([...TENANT_TAG_GUARD_CREATE_ACTIONS]).toEqual([
      "bedrock-agentcore:CreateAgentRuntime",
      "bedrock-agentcore:CreateHarness",
      "bedrock-agentcore:CreateGateway",
    ]);
    for (const action of TENANT_TAG_GUARD_CREATE_ACTIONS) {
      const mislabelled = setsTenant(action, "*", "tenant-b", { principal: "tenant-a" });
      // The create statement is the one statement that holds the value of a create action. Without it nothing refuses
      // the action itself, on whatever resource the service authorizes it: the portal would give the new resource to
      // the tenant it names.
      expect(refusedBy(without(CREATES_OWN), mislabelled)).toEqual([]);
      expect(refusedBy(guard, mislabelled)).toEqual([CREATES_OWN]);
      // The key of a request tag is read in any spelling, so the value is held under every spelling. Such a create
      // is refused by the fifth statement as well: it names the tag under another spelling.
      const spelled: GuardRequest = {
        action,
        resource: "*",
        context: { [PRINCIPAL_TAG]: "tenant-a", "aws:TagKeys": ["Tenant-Id"], "aws:RequestTag/Tenant-Id": "tenant-b" },
      };
      expect(refusedBy(guard, spelled)).toEqual([SET_IN_ONE_SPELLING, CREATES_OWN]);
      expect(refusedBy(without(SET_IN_ONE_SPELLING), spelled)).toEqual([CREATES_OWN]);
      // Twins: its own tenant, no tenant tag, and no tag at all. The last is also what an update of
      // a harness or a Gateway is checked with under these action names, and it must pass.
      expect(refusedBy(guard, setsTenant(action, "*", "tenant-a", { principal: "tenant-a" }))).toEqual([]);
      expect(
        refusedBy(guard, { action, resource: "*", context: { [PRINCIPAL_TAG]: "tenant-a", "aws:TagKeys": ["team"], "aws:RequestTag/team": "travel" } }),
      ).toEqual([]);
      expect(refusedBy(guard, { action, resource: "*", context: { [PRINCIPAL_TAG]: "tenant-a" } })).toEqual([]);
    }
    // A Runtime's and a Gateway's create as measured: the create action and the tag request for its tags, both on the
    // family taken literally. The create statement refuses the first and the value statement the second, so the
    // mislabelled create is held twice, and by each of the two alone.
    for (const [action, family] of MEASURED_CREATES) {
      const live = createOf(action, family, { "tenant-id": "tenant-b" }, "tenant-a");
      expect(live.map((request) => request.action)).toEqual([action, TAG]);
      expect(live.map((request) => refusedBy(guard, request))).toEqual([[CREATES_OWN], [OWN_VALUE]]);
      expect(refusedByAny(without(CREATES_OWN), live)).toEqual([OWN_VALUE]);
      expect(refusedByAny(without(OWN_VALUE), live)).toEqual([CREATES_OWN]);
      expect(refusedByAny(without(CREATES_OWN, OWN_VALUE), live)).toEqual([]);
      // Twins: its own tenant, and no tenant tag.
      expect(refusedByAny(guard, createOf(action, family, { "tenant-id": "tenant-a" }, "tenant-a"))).toEqual([]);
      expect(refusedByAny(guard, createOf(action, family, { team: "travel" }, "tenant-a"))).toEqual([]);
    }
    // A harness's create as measured: the create action on `harness/*`, and the create of the Runtime it manages
    // with the same tags. The mislabelled one is held at the first, and would be held twice more at the second.
    const harness = harnessCreateOf(HARNESS_FAMILY, RUNTIME_FAMILY, { "tenant-id": "tenant-b" }, "tenant-a");
    expect(harness.map((request) => [request.action, request.resource])).toEqual([
      [CREATE_HARNESS, HARNESS_FAMILY],
      [CREATE_RUNTIME, RUNTIME_FAMILY],
      [TAG, RUNTIME_FAMILY],
    ]);
    expect(harness.map((request) => refusedBy(guard, request))).toEqual([[CREATES_OWN], [CREATES_OWN], [OWN_VALUE]]);
    // The statement stands on every resource, which covers the families, and names only the three actions.
    const creation = guard.find((statement) => statement.Sid === CREATES_OWN)!;
    expect(creation.Resource).toBe("*");
    expect(creation.Action).toEqual([...TENANT_TAG_GUARD_CREATE_ACTIONS]);
    // It survives the switch that drops the principal tag statements.
    expect(
      (tenantTagGuardStatements({ protectPrincipalTenantTag: false }) as unknown as GuardStatement[]).map((statement) => statement.Sid),
    ).toContain(CREATES_OWN);
  });

  it("lets a principal without a tenant tag create with the tag, which the first and the third statement refused in the form that was measured first", () => {
    // The stock deployment pipeline: a CloudFormation execution role without a tenant tag creates a Runtime or a
    // Gateway that carries the `tenant-id` stack tag. Measured on 2026-11-30: the tag request of that create names the
    // family taken literally and carries the tag it asks for as the resource's own.
    for (const [action, family] of MEASURED_CREATES) {
      const live = createOf(action, family, { "tenant-id": "tenant-a", team: "travel" });
      expect(live).toEqual([
        { action, resource: family, context: { "aws:TagKeys": ["tenant-id", "team"], [REQUEST_TAG]: "tenant-a", "aws:RequestTag/team": "travel" } },
        {
          action: TAG,
          resource: family,
          context: {
            [RESOURCE_TAG]: "tenant-a",
            "aws:ResourceTag/team": "travel",
            "aws:TagKeys": ["tenant-id", "team"],
            [REQUEST_TAG]: "tenant-a",
            "aws:RequestTag/team": "travel",
          },
        },
      ]);
      expect(refusedByAny(guard, live)).toEqual([]);
      // The defect of the first measurement. The first and the third statement named the whole family, as they do
      // now, and each of them refused that tag request: for IAM the tag "is there" on a resource that is only being
      // created.
      expect(refusedByAny(FIRST_MEASURED, live)).toEqual([STAYS, TENANT_PRINCIPAL_ONLY]);
      for (const sid of [STAYS, TENANT_PRINCIPAL_ONLY]) {
        const alone = FIRST_MEASURED.filter((statement) => statement.Sid === sid);
        expect(refusedBy(alone, live[1])).toEqual([sid]);
        // Twin: the same statement lets the create action itself pass, and a create that names no tenant.
        expect(refusedBy(alone, live[0])).toEqual([]);
        expect(refusedByAny(alone, createOf(action, family, { team: "travel" }))).toEqual([]);
        // The statement as it is now names the same resources and lets the tag request pass. What tells a create from
        // a change is its condition on the request's tag: the tenant asked for is the one the resource "carries".
        const now = guard.filter((statement) => statement.Sid === sid);
        expect(now[0].Resource).toEqual(alone[0].Resource);
        expect([now[0].Resource].flat().some((pattern) => arnLikeMatch(pattern, family))).toBe(true);
        expect(refusedBy(now, live[1])).toEqual([]);
        expect(refusedBy([withoutTheExemption(now[0])], live[1])).toEqual([sid]);
      }
      // What hid it: a tag request on the family that carries no resource tag, which is not what the service sends.
      expect(refusedBy(FIRST_MEASURED, setsTenant(TAG, family, "tenant-a"))).toEqual([]);
      // The form of the second measurement let the create pass by not naming the family at all.
      expect(refusedByAny(SECOND_MEASURED, live)).toEqual([]);
      for (const statement of SECOND_MEASURED.filter((candidate) => [STAYS, TENANT_PRINCIPAL_ONLY].includes(candidate.Sid))) {
        expect([statement.Resource].flat().some((pattern) => arnLikeMatch(pattern, family))).toBe(false);
      }
    }
    // The cases of the table that hold it: refused by the two statements as they stood first, let through now.
    const pipelineCreates = cases.filter(
      (item) => item.action === TAG && onACreateFamily(item) && item.principal === null && item.resource !== null && item.tags?.[GUARD_CASES.tagKey] !== undefined,
    );
    expect(pipelineCreates.map((item) => item.on).sort()).toEqual(["gateway-family", "runtime-family"]);
    for (const item of pipelineCreates) {
      expect(item.resource).toBe(item.tags![GUARD_CASES.tagKey]);
      expect(item.refusedBy).toEqual([]);
      expect(refusedBy(FIRST_MEASURED, requestOf(item))).toEqual([STAYS, TENANT_PRINCIPAL_ONLY]);
    }
    // The statements as they stood one step earlier still: the first without its condition on a tag that is there, the
    // second binding every principal, the third without its condition on the resource. They refused the same request.
    const earlier = FIRST_MEASURED.filter((statement) => [STAYS, OWN_VALUE, TENANT_PRINCIPAL_ONLY].includes(statement.Sid)).map((statement) => {
      const condition = JSON.parse(JSON.stringify(statement.Condition)) as Record<string, Record<string, string | string[]>>;
      if (statement.Sid === STAYS) delete condition.Null;
      if (statement.Sid === OWN_VALUE) delete condition.Null[PRINCIPAL_TAG];
      if (statement.Sid === TENANT_PRINCIPAL_ONLY) delete condition.Null[RESOURCE_TAG];
      return { ...statement, Resource: [...TENANT_TAG_GUARD_RESOURCES], Condition: condition };
    });
    for (const item of pipelineCreates) {
      expect(refusedBy(earlier, requestOf(item))).toEqual([STAYS, OWN_VALUE, TENANT_PRINCIPAL_ONLY]);
    }
    // Twin: what such a principal still cannot do is change or remove a tag that is there.
    expect(refusedBy(guard, setsTenant(TAG, RUNTIME, "tenant-b", { carries: "tenant-a" }))).toEqual([STAYS, TENANT_PRINCIPAL_ONLY]);
    expect(refusedBy(guard, removesTenant(GATEWAY, { carries: "tenant-a" }))).toEqual([STAYS, TENANT_PRINCIPAL_ONLY]);
  });

  it("leaves out a tag request whose tenant is the one the resource carries, which it reads through a policy variable", () => {
    // What IAM does with `${aws:ResourceTag/<key>}` in a condition value was measured before anything of the guard was
    // on a role, with a tag key of its own and one Deny statement: a Runtime that carries `probe-colour=blue`, and one
    // that carries no such tag.
    const probe = (operator: "StringNotEquals" | "StringEquals"): GuardStatement => ({
      Sid: "Probe",
      Effect: "Deny",
      Action: TAG,
      Resource: "*",
      Condition: {
        Null: { "aws:RequestTag/probe-colour": "false" },
        [operator]: { "aws:RequestTag/probe-colour": "${aws:ResourceTag/probe-colour}" },
      },
    });
    const sends = (value: string, carried?: string): GuardRequest => tagRequest(RUNTIME, carried === undefined ? undefined : { "probe-colour": carried }, { "probe-colour": value });
    // The value the resource carries is let through, another value is refused, and a variable without a value
    // satisfies the negated operator.
    expect(refusedBy([probe("StringNotEquals")], sends("blue", "blue"))).toEqual([]);
    expect(refusedBy([probe("StringNotEquals")], sends("red", "blue"))).toEqual(["Probe"]);
    expect(refusedBy([probe("StringNotEquals")], sends("blue"))).toEqual(["Probe"]);
    // The twins under the other operator. Were the text of the variable taken literally, the first request above
    // would be refused and the first one here allowed.
    expect(refusedBy([probe("StringEquals")], sends("blue", "blue"))).toEqual(["Probe"]);
    expect(refusedBy([probe("StringEquals")], sends("green", "blue"))).toEqual([]);

    // In the guard the variable stands in the first and the third statement, beside the condition that the resource
    // carries the tag, so it always has a value where it is read.
    const exempting = guard.filter((statement) => JSON.stringify(statement).includes("${aws:ResourceTag/tenant-id}"));
    expect(exempting.map((statement) => statement.Sid)).toEqual([STAYS, TENANT_PRINCIPAL_ONLY]);
    for (const statement of exempting) {
      expect(statement.Condition!.Null[RESOURCE_TAG]).toBe("false");
      expect(statement.Condition!.StringNotEquals[REQUEST_TAG]).toBe("${aws:ResourceTag/tenant-id}");
    }
    for (const resource of [RUNTIME, GATEWAY]) {
      // A principal without a tenant tag sends the value that is there, alone or among other tags: let through.
      const again = setsTenant(TAG, resource, "tenant-a", { carries: "tenant-a" });
      expect(refusedBy(guard, again)).toEqual([]);
      expect(refusedBy(guard, tagRequest(resource, { "tenant-id": "tenant-a" }, { team: "travel", "tenant-id": "tenant-a" }))).toEqual([]);
      // The forms that were measured before refused it, by the first and the third statement.
      expect(refusedBy(SECOND_MEASURED, again)).toEqual([STAYS, TENANT_PRINCIPAL_ONLY]);
      expect(refusedBy(FIRST_MEASURED, again)).toEqual([STAYS, TENANT_PRINCIPAL_ONLY]);
      // It changes the tag: refused by both.
      expect(refusedBy(guard, setsTenant(TAG, resource, "tenant-b", { carries: "tenant-a" }))).toEqual([STAYS, TENANT_PRINCIPAL_ONLY]);
      // It removes the tag: refused by both. An untag request has no request tag, and StringNotEquals holds for a
      // key that is absent.
      expect(refusedBy(guard, removesTenant(resource, { carries: "tenant-a" }))).toEqual([STAYS, TENANT_PRINCIPAL_ONLY]);
      // Another tenant sets its own tenant: refused by the first statement, as before.
      expect(refusedBy(guard, setsTenant(TAG, resource, "tenant-b", { principal: "tenant-b", carries: "tenant-a" }))).toEqual([STAYS]);
      // Another tenant sends the value that is there: still refused, by the value statement alone. It was refused by
      // the first statement as well.
      const byAnother = setsTenant(TAG, resource, "tenant-a", { principal: "tenant-b", carries: "tenant-a" });
      expect(refusedBy(guard, byAnother)).toEqual([OWN_VALUE]);
      expect(refusedBy(SECOND_MEASURED, byAnother)).toEqual([STAYS, OWN_VALUE]);
      // A resource that carries no tag is not theirs at all: a principal without a tenant gives it one.
      expect(refusedBy(exempting, setsTenant(TAG, resource, "tenant-a"))).toEqual([]);
    }
    // The cases of the table that rest on it: a principal without a tenant tag whose tag request names, in one
    // spelling, the tenant the resource carries. On a Runtime or Gateway that exists, on the family a create names,
    // and in the two tag requests of an endpoint's create. Each passes, and each is refused by both statements as soon
    // as the condition is taken out of them.
    const resting = cases.filter(
      (item) =>
        item.action === TAG &&
        item.principal === null &&
        item.resource !== null &&
        tenantTagsOf(item).length === 1 &&
        item.tags![GUARD_CASES.tagKey] === item.resource,
    );
    expect(resting.map((item) => item.name)).toEqual([
      "a principal without a tenant sends the value the Runtime already has",
      "a create's tags on the Runtime family: a principal without a tenant",
      "a create's tags on the Gateway family: a principal without a tenant",
      "a principal without a tenant sends the value the Runtime already has, among other tags",
      "a principal without a tenant sends the value the Gateway already has",
      "an endpoint's tags on the endpoint family: a principal without a tenant",
      "an endpoint's tags on its Runtime, which names the same tenant: a principal without a tenant",
      "an endpoint's tags on its Runtime, which names none: a principal without a tenant (the request's tag is carried as the Runtime's)",
    ]);
    for (const item of resting) {
      expect(item.refusedBy).toEqual([]);
      expect(refusedBy(exempting.map(withoutTheExemption), requestOf(item))).toEqual([STAYS, TENANT_PRINCIPAL_ONLY]);
    }
  });

  it("creates a Runtime endpoint as the two tag requests it was measured to be, for the tenant its Runtime names", () => {
    // Measured 2026-11-30: `CreateAgentRuntimeEndpoint` with tags is authorized as a tag request on the Runtime's own
    // ARN, which carries the Runtime's tenant tag (and, where the Runtime carries none, the tag the request asks
    // for), and as a tag request on the endpoints of that Runtime taken literally, which carries the tag the request
    // asks for as the resource's own.
    const own = endpointCreateOf(RUNTIME, A, { "tenant-id": A, team: "travel" });
    expect(own).toEqual([
      { action: TAG, resource: RUNTIME, context: { [RESOURCE_TAG]: A, "aws:TagKeys": ["tenant-id", "team"], [REQUEST_TAG]: A, "aws:RequestTag/team": "travel" } },
      {
        action: TAG,
        resource: ENDPOINT_FAMILY,
        context: { [RESOURCE_TAG]: A, "aws:ResourceTag/team": "travel", "aws:TagKeys": ["tenant-id", "team"], [REQUEST_TAG]: A, "aws:RequestTag/team": "travel" },
      },
    ]);
    // On a Runtime that names none, the first of the two carries the tag the request asks for.
    expect(endpointCreateOf(RUNTIME, undefined, { "tenant-id": B })[0].context[RESOURCE_TAG]).toBe(B);
    // On a Runtime that names a tenant, the first carries the Runtime's tag and the second the request's.
    expect(endpointCreateOf(RUNTIME, A, { "tenant-id": B }).map((request) => request.context[RESOURCE_TAG])).toEqual([A, B]);

    // The steps of the measurement, each with what refused it, request by request: [on the Runtime, on its endpoints].
    type Step = readonly [string, GuardRequest[], readonly [string[], string[]]];
    const steps: Step[] = [
      // A principal without a tenant tag, with the tenant its Runtime names: the stock pipeline's endpoint.
      ["EP1", endpointCreateOf(RUNTIME, A, { "tenant-id": A }), [[], []]],
      ["EP2", endpointCreateOf(RUNTIME, A, { team: "travel" }), [[], []]],
      // A tenant principal with its own tenant, on a Runtime that names its tenant.
      ["EP3", endpointCreateOf(RUNTIME, A, { "tenant-id": A }, A), [[], []]],
      // With another tenant than the Runtime's: refused for everybody.
      ["EP4", endpointCreateOf(RUNTIME, A, { "tenant-id": B }, A), [[OWN_VALUE], [OWN_VALUE]]],
      ["EP7", endpointCreateOf(RUNTIME, A, { "tenant-id": B }, B), [[STAYS], []]],
      ["EP8", endpointCreateOf(RUNTIME, A, { "tenant-id": B }), [[STAYS, TENANT_PRINCIPAL_ONLY], []]],
      // Under another spelling, alone and beside the tag.
      ["EP5", endpointCreateOf(RUNTIME, A, { "Tenant-Id": A }), [[ONE_SPELLING, SET_IN_ONE_SPELLING], [ONE_SPELLING, SET_IN_ONE_SPELLING]]],
      ["EP6", endpointCreateOf(RUNTIME, A, { "tenant-id": B, "Tenant-Id": A }, A), [[SET_IN_ONE_SPELLING], [SET_IN_ONE_SPELLING]]],
      // On a Runtime that names none: a tenant principal its own tenant, a principal without a tenant any tenant.
      ["EP9", endpointCreateOf(RUNTIME, undefined, { "tenant-id": A }, A), [[], []]],
      ["EP10", endpointCreateOf(RUNTIME, undefined, { "tenant-id": B }), [[], []]],
      ["EP11", endpointCreateOf(RUNTIME, undefined, { "tenant-id": B }, A), [[OWN_VALUE], [OWN_VALUE]]],
    ];
    for (const [step, requests, expected] of steps) {
      expect(`${step}: ${JSON.stringify(requests.map((request) => refusedBy(guard, request)))}`).toBe(`${step}: ${JSON.stringify(expected)}`);
    }
    // Every refusal stands beside an endpoint that is created.
    expect(steps.filter(([, , expected]) => expected.flat().length === 0).map(([step]) => step)).toEqual(["EP1", "EP2", "EP3", "EP9", "EP10"]);

    // The defect of the second measurement: the form of commit dc8da49 refused the stock pipeline's endpoint. Its
    // first and third statement named `runtime/??*`, which covers a Runtime's ARN and the endpoints under it, and
    // held no condition on the request's tag.
    const stock = endpointCreateOf(RUNTIME, A, { "tenant-id": A });
    expect(stock.map((request) => refusedBy(SECOND_MEASURED, request))).toEqual([
      [STAYS, TENANT_PRINCIPAL_ONLY],
      [STAYS, TENANT_PRINCIPAL_ONLY],
    ]);
    expect(TENANT_TAG_GUARD_CLAIMABLE_RESOURCES.some((pattern) => arnLikeMatch(pattern, ENDPOINT_FAMILY))).toBe(true);
    expect(refusedByAny(guard, stock)).toEqual([]);
    // Twin in that form: a tenant principal's endpoint for its own tenant passed, as it does now.
    expect(refusedByAny(SECOND_MEASURED, endpointCreateOf(RUNTIME, A, { "tenant-id": A }, A))).toEqual([]);

    // The cases of the table named "an endpoint's tags on ..." are these requests.
    const named = (name: string): GuardRequest => requestOf(cases.find((item) => item.name === name)!);
    expect(named("an endpoint's tags on the endpoint family: a principal without a tenant")).toEqual(stock[1]);
    expect(named("an endpoint's tags on its Runtime, which names the same tenant: a principal without a tenant")).toEqual(stock[0]);
    expect(named("an endpoint's tags on its Runtime, which names another tenant: a principal without a tenant")).toEqual(steps[5][1][0]);
    expect(named("an endpoint's tags on its Runtime, which names another tenant: a tenant principal with its own tenant")).toEqual(steps[4][1][0]);
    expect(named("an endpoint's tags on its Runtime, which names none: a tenant principal with its own tenant (the request's tag is carried as the Runtime's)")).toEqual(
      steps[8][1][0],
    );
    expect(named("an endpoint's tags on the endpoint family: the tag under another spelling")).toEqual({
      ...steps[6][1][1],
      // The table writes the resource's tag under the policy's spelling; IAM reads it in any.
      context: { [RESOURCE_TAG]: A, "aws:TagKeys": ["Tenant-Id"], "aws:RequestTag/Tenant-Id": A },
    });
    const endpointCases = cases.filter((item) => item.name.startsWith("an endpoint's tags on "));
    expect(endpointCases).toHaveLength(13);
    expect(endpointCases.filter((item) => item.on === "runtime-endpoint-family")).toHaveLength(5);
    expect(endpointCases.filter((item) => item.on === "runtime")).toHaveLength(8);
    // Each of them names the step of the measurement that sent it.
    for (const item of endpointCases) expect(`${item.name}: ${item.measured}`).toMatch(/: EP\d+(, EP\d+)?$/);
  });

  it("answered the cases, in the form of the third measurement, as the statements of commit dc8da49 did, but for what the two corrections are about", () => {
    // What the ten statements of the third measurement changed against the form before them, case by case, over the
    // 170 cases the file held with that measurement. A request is read the same way under both forms: a tag in two
    // spellings from the spelling that is not the policy's.
    const held = cases.slice(0, 170);
    const before = (item: GuardCase): string[] => refusedBy(SECOND_MEASURED, requestOf(item));
    const then = (item: GuardCase): string[] => refusedBy(THIRD_MEASURED, requestOf(item));
    // The file states the answers of the guard as it is. For those 170 cases they are the answers of the third form,
    // but for the one that the fourth measurement changed.
    expect(held.filter((item) => then(item).join() !== item.refusedBy.join()).map((item) => item.name)).toEqual([
      "a tenant removes the tenant tag of a Runtime that names none",
    ]);
    const changed = held.filter((item) => before(item).join() !== then(item).join());
    // Of the 120 cases the file held at that commit, 18 change their answer.
    expect(changed.filter((item) => item.measured === undefined)).toHaveLength(18);
    const patterns = tenantTagOtherSpellingPatterns();
    for (const item of changed) {
      const was = before(item);
      const now = then(item);
      const gained = now.filter((sid) => !was.includes(sid));
      const lost = was.filter((sid) => !now.includes(sid));
      // What refuses now and did not: the fifth statement, and no other. It refuses a tag request or a create with a
      // key that one of its patterns matches.
      expect(`${item.name}: ${gained.join()}`).toBe(`${item.name}: ${gained.length > 0 ? SET_IN_ONE_SPELLING : ""}`);
      if (gained.length > 0) {
        expect([TAG, ...TENANT_TAG_GUARD_CREATE_ACTIONS]).toContain(item.action);
        expect(Object.keys(item.tags ?? {}).some((key) => patterns.some((pattern) => arnLikeMatch(pattern, key)))).toBe(true);
      }
      // What refused and no longer does: the first or the third statement, for a tag request whose tenant is the one
      // the resource carries. Nothing changes on the resource.
      expect(`${item.name}: ${lost.filter((sid) => ![STAYS, TENANT_PRINCIPAL_ONLY].includes(sid)).join()}`).toBe(`${item.name}: `);
      if (lost.length > 0) {
        const request = requestOf(item);
        expect(item.action).toBe(TAG);
        expect(contextValue(request.context, REQUEST_TAG)).toBeDefined();
        expect(`${item.name}: ${String(contextValue(request.context, REQUEST_TAG))}`).toBe(`${item.name}: ${String(contextValue(request.context, RESOURCE_TAG))}`);
      }
    }
    // No request of the table that was refused is let through, but one that sends the value that is there: by a
    // principal without a tenant tag on a Runtime or Gateway, and in the two tag requests of an endpoint's create.
    const letThrough = changed.filter((item) => before(item).length > 0 && then(item).length === 0);
    expect(letThrough.map((item) => item.name)).toEqual([
      "a principal without a tenant sends the value the Runtime already has",
      "a principal without a tenant sends the value the Runtime already has, among other tags",
      "a principal without a tenant sends the value the Gateway already has",
      "an endpoint's tags on the endpoint family: a principal without a tenant",
      "an endpoint's tags on its Runtime, which names the same tenant: a principal without a tenant",
      "an endpoint's tags on its Runtime, which names none: a principal without a tenant (the request's tag is carried as the Runtime's)",
    ]);
    for (const item of letThrough) expect(item.principal).toBeNull();

    // What the form of commit dc8da49 rested on: that a tag request on a Runtime or Gateway that exists is never
    // authorized against the family. Its first and third statement did not name that string, so there another tenant
    // could have written its own tenant and anyone could have removed the tag. The third form names the whole family
    // again and refuses both, and so does the guard as it is.
    for (const family of [RUNTIME_FAMILY, GATEWAY_FAMILY]) {
      const taken = setsTenant(TAG, family, "tenant-b", { principal: "tenant-b", carries: "tenant-a" });
      const stripped = removesTenant(family, { principal: "tenant-b", carries: "tenant-a" });
      expect(refusedBy(SECOND_MEASURED, taken)).toEqual([]);
      expect(refusedBy(SECOND_MEASURED, stripped)).toEqual([]);
      for (const form of [THIRD_MEASURED, guard]) {
        expect(refusedBy(form, taken)).toEqual([STAYS]);
        expect(refusedBy(form, stripped)).toEqual([STAYS]);
        expect(refusedBy(form, removesTenant(family, { carries: "tenant-a" }))).toEqual([STAYS, TENANT_PRINCIPAL_ONLY]);
        // The value is held there as it was: no tenant principal writes another tenant's value on a family.
        expect(refusedBy(form, setsTenant(TAG, family, "tenant-a", { principal: "tenant-b", carries: "tenant-a" }))).toEqual([OWN_VALUE]);
      }
    }
    // A tag request on a Runtime or Gateway that exists names that resource's own ARN (measured: every refusal named
    // it), and another tenant and a principal without a tenant are refused there as before.
    for (const resource of [RUNTIME, GATEWAY, GUARD_CASES.resources["runtime-elsewhere"]]) {
      for (const form of [SECOND_MEASURED, THIRD_MEASURED, guard]) {
        expect(refusedBy(form, setsTenant(TAG, resource, "tenant-b", { principal: "tenant-b", carries: "tenant-a" }))).toEqual([STAYS]);
        expect(refusedBy(form, removesTenant(resource, { principal: "tenant-b", carries: "tenant-a" }))).toEqual([STAYS]);
        expect(refusedBy(form, setsTenant(TAG, resource, "tenant-b", { carries: "tenant-a" }))).toEqual([STAYS, TENANT_PRINCIPAL_ONLY]);
        expect(refusedBy(form, removesTenant(resource, { carries: "tenant-a" }))).toEqual([STAYS, TENANT_PRINCIPAL_ONLY]);
      }
    }
  });

  it("refuses a tenant principal that removes the tenant tag where authorization sees none, which the form of the third measurement let through", () => {
    // What the fourth measurement found. For some minutes after a tenant is assigned to a Runtime or Gateway that
    // named none, authorization can still answer for a resource without the tag, while the tag store holds it. In the
    // form of the third measurement no statement named an untag request by a tenant principal there: the first and
    // the third need the resource's tag to be there, the fourth needs another spelling, the fifth names no removal,
    // and the claim statement named the tag request alone. Measured with that form: a principal of another tenant
    // that sent the request every 1.5 seconds removed the tag 13.5 seconds after the assignment on a Runtime and 51.0
    // seconds after it on a Gateway, and with its first request where its requests had been running before. With the
    // removal named in the claim statement, 486 such requests in six series and 281 in a seventh were all refused.
    const then = (item: GuardCase): string[] => refusedBy(THIRD_MEASURED, requestOf(item));
    const changed = cases.filter((item) => then(item).join() !== item.refusedBy.join());
    expect(changed.map((item) => item.name)).toEqual([
      "a tenant removes the tenant tag of a Runtime that names none",
      "a tenant removes the tenant tag of a Runtime right after a create that carried none",
      "another tenant removes the tag of a Runtime that was just assigned a tenant, while authorization does not yet see it",
      "the tenant a Runtime was just assigned to removes the tag, while authorization does not yet see it",
      "a tenant removes the tenant tag of a Gateway right after a create that carried none",
      "a tenant removes the tenant tag of a Gateway that names none",
      "another tenant removes the tag of a Gateway that was just assigned a tenant, while authorization does not yet see it",
      "the tenant a Gateway was just assigned to removes the tag, while authorization does not yet see it",
      "another tenant removes the tenant tag of a Runtime endpoint that names none",
    ]);
    // Each is a removal that names the tag as it is spelled, by a principal that carries a tenant, where authorization
    // sees no tenant tag, on a Runtime, a Gateway or an endpoint that exists. It passed, and the claim statement
    // refuses it now, and no other.
    const removesWhereNoneIsSeen = (item: GuardCase): boolean =>
      item.action === UNTAG &&
      (item.keys ?? []).includes(GUARD_CASES.tagKey) &&
      item.principal !== null &&
      item.resource === null &&
      ["runtime", "gateway", "runtime-endpoint"].includes(item.on);
    expect(cases.filter(removesWhereNoneIsSeen)).toEqual(changed);
    for (const item of changed) {
      expect(then(item)).toEqual([]);
      expect(item.refusedBy).toEqual([NO_CLAIM]);
      expect(refusedBy(without(NO_CLAIM), requestOf(item))).toEqual([]);
    }
    // The other 196 cases are answered by the third form as the file states them.
    expect(cases.filter((item) => then(item).join() === item.refusedBy.join())).toHaveLength(cases.length - 9);

    for (const resource of [RUNTIME, GATEWAY]) {
      // The request of the series: another tenant removes the tag that tenant-a was just assigned. `unseen` is the
      // request as it is answered while authorization does not yet see the tag, `seen` once it does.
      const unseen = removesTenant(resource, { principal: B });
      const seen = removesTenant(resource, { principal: B, carries: A });
      expect(refusedBy(THIRD_MEASURED, seen)).toEqual([STAYS]);
      expect(refusedBy(THIRD_MEASURED, unseen)).toEqual([]);
      expect(refusedBy(guard, seen)).toEqual([STAYS]);
      expect(refusedBy(guard, unseen)).toEqual([NO_CLAIM]);
      // Refused in both states, by one statement each: a live answer does not tell them apart.
      expect(refusedBy(without(NO_CLAIM), unseen)).toEqual([]);
      expect(refusedBy(without(STAYS), seen)).toEqual([]);
      // The sensor of the series tells them apart: the resource's own tenant sets its own value again. It passes
      // where the tag is seen and is refused by the claim statement where it is not, in both forms. Measured with the
      // guard as it is: no tag was seen at 0, 0, 2, 4, 38 and 31 of the 81 moments of the six series.
      for (const form of [THIRD_MEASURED, guard]) {
        expect(refusedBy(form, setsTenant(TAG, resource, A, { principal: A, carries: A }))).toEqual([]);
        expect(refusedBy(form, setsTenant(TAG, resource, A, { principal: A }))).toEqual([NO_CLAIM]);
        // No take-over followed in either form: the other tenant's own tag request is refused in both states.
        expect(refusedBy(form, setsTenant(TAG, resource, B, { principal: B }))).toEqual([NO_CLAIM]);
        expect(refusedBy(form, setsTenant(TAG, resource, B, { principal: B, carries: A }))).toEqual([STAYS]);
      }

      // What naming the removal gives up.
      // A tenant principal no longer removes a tenant tag where authorization sees none. Where the resource carries
      // none, a request that did nothing is refused now.
      expect(refusedBy(THIRD_MEASURED, removesTenant(resource, { principal: A }))).toEqual([]);
      expect(refusedBy(guard, removesTenant(resource, { principal: A }))).toEqual([NO_CLAIM]);
      // While a tag that was just assigned is not yet seen, that is the resource's own tenant as well. Once the tag
      // is seen, its removal passes as before (sent in each of the seven series, after 20 answers in a row had shown
      // the tag).
      expect(refusedBy(guard, removesTenant(resource, { principal: A, carries: A }))).toEqual([]);
      // A removal of several keys is refused as a whole when the tenant tag is one of them.
      const several: GuardRequest = { action: UNTAG, resource, context: { [PRINCIPAL_TAG]: A, "aws:TagKeys": ["team", "tenant-id"] } };
      expect(refusedBy(guard, several)).toEqual([NO_CLAIM]);
      expect(refusedBy(THIRD_MEASURED, several)).toEqual([]);

      // What it leaves as it was.
      // Another key, by the same principal on the same resource: the twin that was sent in each series.
      expect(refusedBy(guard, { ...several, context: { ...several.context, "aws:TagKeys": ["team"] } })).toEqual([]);
      expect(refusedBy(guard, { ...unseen, context: { ...unseen.context, "aws:TagKeys": ["team"] } })).toEqual([]);
      // A principal without a tenant tag: the claim statement does not bind it. It gives a tenant to what names none,
      // and is not refused a removal there. (Where a tag that was just assigned is not yet seen, it can remove it.)
      expect(refusedBy(guard, setsTenant(TAG, resource, A))).toEqual([]);
      expect(refusedBy(guard, removesTenant(resource))).toEqual([]);
      // Where the tag is seen, that principal is refused the removal as before.
      expect(refusedBy(guard, removesTenant(resource, { carries: A }))).toEqual([STAYS, TENANT_PRINCIPAL_ONLY]);
      // The claim statement compares the keys exactly. A removal under another spelling alone is the fourth
      // statement's, whatever authorization sees.
      const respelled: GuardRequest = { action: UNTAG, resource, context: { [PRINCIPAL_TAG]: B, "aws:TagKeys": ["Tenant-Id"] } };
      expect(refusedBy(guard, respelled)).toEqual([ONE_SPELLING]);
      expect(refusedBy(guard, { ...respelled, context: { ...respelled.context, [RESOURCE_TAG]: A } })).toEqual([ONE_SPELLING]);
    }
    // The statement reaches what it reached: ids of two characters or more. Not the family taken literally, not a
    // harness and not a Memory.
    for (const resource of [RUNTIME_FAMILY, GATEWAY_FAMILY, GUARD_CASES.resources.harness, GUARD_CASES.resources.memory]) {
      expect(refusedBy(guard, removesTenant(resource, { principal: B }))).toEqual([]);
    }

    // The cases of the series after an assignment stand in pairs: the same request while authorization does not yet
    // see the tag that was assigned, and once it sees it.
    const whileUnseen = cases.filter((item) => /, while authorization does not yet see (it|the tag)$/.test(item.name));
    expect(whileUnseen).toHaveLength(6);
    for (const item of whileUnseen) {
      const twin = cases.find((other) => other.name === item.name.replace(/, while authorization does not yet see (it|the tag)$/, ", once authorization sees $1"));
      expect(`${item.name}: ${twin !== undefined}`).toBe(`${item.name}: true`);
      expect({ ...twin!, name: "", resource: null, refusedBy: [], measured: undefined }).toEqual({ ...item, name: "", refusedBy: [], measured: undefined });
      expect(item.resource).toBeNull();
      expect(twin!.resource).toBe(A);
      // Not yet seen: the claim statement, whichever tenant asks. Seen: the first statement for another tenant, and
      // nothing for the tenant the tag names.
      expect(item.refusedBy).toEqual([NO_CLAIM]);
      expect(twin!.refusedBy).toEqual(item.principal === A ? [] : [STAYS]);
    }
    // Right after a create that carried the tag it was seen at once (81 of 81 requests, on a Gateway and on a
    // Runtime): those cases state the one state.
    const afterACreate = cases.filter((item) => / right after a create that carried (it|the tag)$/.test(item.name));
    expect(afterACreate.map((item) => [item.on, item.resource, item.refusedBy])).toEqual([
      ["runtime", A, [STAYS]],
      ["runtime", A, []],
      ["gateway", A, [STAYS]],
      ["gateway", A, []],
    ]);
  });

  it("holds the tenant tag of a Runtime endpoint that exists by the endpoint's own tags, as it holds a Runtime's", () => {
    // Measured in the fourth measurement: for a tag request or an untag request on an endpoint's own ARN, IAM reads the
    // endpoint's own tags as the resource's, and not its Runtime's. A tenant principal that gave its own tenant to an
    // endpoint without the tenant tag was refused, although the endpoint's Runtime names that tenant.
    const steps: readonly (readonly [string, GuardRequest, string[]])[] = [
      ["CE1", setsTenant(TAG, ENDPOINT, B, { principal: B, carries: A }), [STAYS]],
      ["CE2", removesTenant(ENDPOINT, { principal: B, carries: A }), [STAYS]],
      ["CE3", setsTenant(TAG, ENDPOINT, A, { principal: A, carries: A }), []],
      ["CE4", setsTenant(TAG, ENDPOINT, A, { principal: A }), [NO_CLAIM]],
      ["CE5", removesTenant(ENDPOINT, { principal: B }), [NO_CLAIM]],
      ["CE6", setsTenant(TAG, ENDPOINT, B, { principal: B }), [NO_CLAIM]],
    ];
    for (const [step, request, expected] of steps) {
      expect(`${step}: ${refusedBy(guard, request).join()}`).toBe(`${step}: ${expected.join()}`);
      // The case of the table that names the step is that request.
      const item = cases.find((candidate) => candidate.measured === step)!;
      expect(item.on).toBe("runtime-endpoint");
      expect(requestOf(item)).toEqual(request);
      expect(item.refusedBy).toEqual(expected);
    }
    // Had IAM read the Runtime's tags for CE4, the request would have carried the Runtime's tenant as the resource's,
    // and would have passed.
    expect(refusedBy(guard, setsTenant(TAG, ENDPOINT, A, { principal: A, carries: A }))).toEqual([]);
    // CE5 is the removal that the form of the third measurement let through.
    expect(refusedBy(THIRD_MEASURED, steps[4][1])).toEqual([]);
    // The patterns of every statement that holds a Runtime cover an endpoint's own ARN: the whole family, and ids of
    // two characters or more.
    for (const pattern of [...TENANT_TAG_GUARD_RESOURCES, ...TENANT_TAG_GUARD_CLAIMABLE_RESOURCES].filter((resource) => resource.includes(":runtime/"))) {
      expect(arnLikeMatch(pattern, ENDPOINT)).toBe(true);
    }
    // So an endpoint that exists is answered as its Runtime is, request for request, by its own tags.
    const onRuntime = cases.filter((item) => item.on === "runtime" && [TAG, UNTAG].includes(item.action));
    for (const item of onRuntime) expect(refusedBy(guard, { ...requestOf(item), resource: ENDPOINT })).toEqual(item.refusedBy);
    // Only a principal without a tenant tag gives an endpoint that names none a tenant: on the endpoint's own tags
    // that passes. It was sent once, inside the service control policy, on an endpoint whose Runtime named another
    // tenant (step CE8 of the attachment run), and was refused there on the Runtime's ARN, where the same request is
    // authorized as well. On an endpoint whose Runtime names none it was not sent.
    expect(refusedBy(guard, setsTenant(TAG, ENDPOINT, A))).toEqual([]);
    // The twin beside the two refused removals, the endpoint's own tenant removing its tag, was not sent in the fourth
    // measurement. The attachment run sent it inside the service control policy, and it passed.
    const twin = cases.find((item) => item.name === "the tenant of a Runtime endpoint removes its own tenant tag")!;
    expect(twin.measured).toBe("attachment run: CE7");
    expect(requestOf(twin)).toEqual(removesTenant(ENDPOINT, { principal: A, carries: A }));
    expect(twin.refusedBy).toEqual([]);
    // The seven cases on an endpoint that exists are tag requests and untag requests, and none is a create's.
    const onAnEndpoint = cases.filter((item) => item.on === "runtime-endpoint");
    expect(onAnEndpoint).toHaveLength(7);
    for (const item of onAnEndpoint) {
      expect([TAG, UNTAG]).toContain(item.action);
      expect(item.name.startsWith("an endpoint's tags on ")).toBe(false);
    }
  });

  it("takes a tenant tag with an empty value for a tag that is there", () => {
    // Measured in the fourth measurement, on a Runtime whose `tenant-id` was there with an empty value: a principal
    // without a tenant tag that assigned a tenant was refused, which it is not on a Runtime that names none. So for
    // IAM the tag is there. By the statements a principal without a tenant tag then neither changes nor removes it,
    // and neither does a principal that carries a tenant: the repair is for a principal the policy does not bind.
    const empty = { carries: "" };
    const assigned = setsTenant(TAG, RUNTIME, A, empty);
    expect(assigned.context[RESOURCE_TAG]).toBe("");
    expect(refusedBy(guard, assigned)).toEqual([STAYS, TENANT_PRINCIPAL_ONLY]);
    // Twin: the same request on a Runtime that names none.
    expect(refusedBy(guard, setsTenant(TAG, RUNTIME, A))).toEqual([]);
    const removed = removesTenant(RUNTIME, { principal: B, ...empty });
    expect(refusedBy(guard, removed)).toEqual([STAYS]);
    // Were the empty tag taken for none, the claim statement would refuse that removal and the assignment would pass.
    expect(refusedBy(guard, removesTenant(RUNTIME, { principal: B }))).toEqual([NO_CLAIM]);
    // The two cases of the table are those requests.
    expect(requestOf(cases.find((item) => item.measured === "CV1")!)).toEqual(removed);
    expect(requestOf(cases.find((item) => item.measured === "CV2")!)).toEqual(assigned);
    // Read from the statements, not sent: no tenant principal changes or removes it, and a principal without a tenant
    // tag does not remove it. The one request that passes sends the empty value again.
    for (const principal of [A, B]) {
      expect(refusedBy(guard, setsTenant(TAG, RUNTIME, principal, { principal, ...empty }))).toEqual([STAYS]);
      expect(refusedBy(guard, removesTenant(RUNTIME, { principal, ...empty }))).toEqual([STAYS]);
    }
    expect(refusedBy(guard, removesTenant(RUNTIME, empty))).toEqual([STAYS, TENANT_PRINCIPAL_ONLY]);
    expect(refusedBy(guard, setsTenant(TAG, RUNTIME, "", empty))).toEqual([]);
  });

  it("serves a tenant principal that creates for its own tenant, and holds the value and the spelling of what anyone creates with", () => {
    for (const [action, family] of MEASURED_CREATES) {
      // Its own tenant: neither half of the create is refused. The tag request carries the tenant it asks for, which
      // is the principal's own, so the first statement let it pass in every form that was measured.
      const own = createOf(action, family, { "tenant-id": "tenant-a" }, "tenant-a");
      expect(refusedByAny(guard, own)).toEqual([]);
      expect(refusedByAny(FIRST_MEASURED, own)).toEqual([]);
      // Another tenant: the value statement refuses the tag request and the create statement the create.
      expect(refusedByAny(guard, createOf(action, family, { "tenant-id": "tenant-b" }, "tenant-a"))).toEqual([OWN_VALUE, CREATES_OWN]);
      // The tag only under another spelling: refused for everybody, at the create action by the fifth statement and
      // at the tag request by the fourth and the fifth. In the form of commit dc8da49 the tag request alone refused
      // it, and the create action passed.
      for (const principal of ["tenant-a", undefined]) {
        const spelled = createOf(action, family, { "Tenant-Id": "tenant-a" }, principal);
        expect(spelled.map((request) => refusedBy(guard, request))).toEqual([[SET_IN_ONE_SPELLING], [ONE_SPELLING, SET_IN_ONE_SPELLING]]);
        expect(spelled.map((request) => refusedBy(SECOND_MEASURED, request))).toEqual([[], [ONE_SPELLING]]);
        expect(refusedByAny(without(ONE_SPELLING), spelled)).toEqual([SET_IN_ONE_SPELLING]);
        expect(refusedByAny(without(SET_IN_ONE_SPELLING), spelled)).toEqual([ONE_SPELLING]);
        expect(refusedByAny(without(ONE_SPELLING, SET_IN_ONE_SPELLING), spelled)).toEqual([]);
      }
      expect(refusedByAny(guard, createOf(action, family, { "Tenant-Id": "tenant-b" }, "tenant-a"))).toEqual([
        OWN_VALUE,
        ONE_SPELLING,
        SET_IN_ONE_SPELLING,
        CREATES_OWN,
      ]);
      // Twins: other tags, and no tags at all.
      for (const principal of ["tenant-a", undefined]) {
        expect(refusedByAny(guard, createOf(action, family, { team: "travel" }, principal))).toEqual([]);
        expect(refusedByAny(guard, createOf(action, family, undefined, principal))).toEqual([]);
      }
    }
    // A harness for its own tenant: neither its create action nor the create of the Runtime it manages is refused.
    expect(refusedByAny(guard, harnessCreateOf(HARNESS_FAMILY, RUNTIME_FAMILY, { "tenant-id": "tenant-a" }, "tenant-a"))).toEqual([]);
    expect(refusedBy(guard, setsTenant(CREATE_HARNESS, "*", "tenant-a", { principal: "tenant-a" }))).toEqual([]);
    // The same tag request on the ARN of a Runtime or Gateway that carries no tag is not a create. It is a claim of a
    // resource that exists, and is refused as one.
    expect(refusedBy(guard, setsTenant(TAG, RUNTIME, "tenant-a", { principal: "tenant-a" }))).toEqual([NO_CLAIM]);
    expect(refusedBy(guard, setsTenant(TAG, GATEWAY, "tenant-a", { principal: "tenant-a" }))).toEqual([NO_CLAIM]);
    // What the claim statement names, and it alone: every id of two characters or more, which is every id. By the
    // patterns of the API reference the shortest id has twelve.
    expect([...TENANT_TAG_GUARD_CLAIMABLE_RESOURCES]).toEqual([
      "arn:aws:bedrock-agentcore:*:*:runtime/??*",
      "arn:aws:bedrock-agentcore:*:*:gateway/??*",
    ]);
    expect(guard.filter((statement) => JSON.stringify(statement.Resource).includes("??")).map((statement) => statement.Sid)).toEqual([NO_CLAIM]);
    expect(guard.find((statement) => statement.Sid === NO_CLAIM)!.Resource).toEqual([...TENANT_TAG_GUARD_CLAIMABLE_RESOURCES]);
    const claimable = (arn: string): boolean => TENANT_TAG_GUARD_CLAIMABLE_RESOURCES.some((pattern) => arnLikeMatch(pattern, arn));
    for (const id of ["travel_agent-0123456789", "a-0123456789", "ab", "x1", "travel_agent-0123456789/runtime-endpoint/DEFAULT"]) {
      expect(claimable(`arn:aws:bedrock-agentcore:eu-west-1:444444444444:runtime/${id}`)).toBe(true);
      expect(claimable(`arn:aws:bedrock-agentcore:us-west-2:555555555555:gateway/${id}`)).toBe(true);
    }
    for (const arn of [
      RUNTIME_FAMILY,
      GATEWAY_FAMILY,
      "arn:aws:bedrock-agentcore:eu-west-1:444444444444:runtime/",
      "arn:aws:bedrock-agentcore:eu-west-1:444444444444:runtime/x",
      GUARD_CASES.resources.memory,
      GUARD_CASES.resources.harness,
      HARNESS_FAMILY,
      "*",
    ]) {
      expect(claimable(arn)).toBe(false);
    }
    // The first four statements name the whole family, the string taken literally included, and with it a Runtime's
    // endpoints taken literally: they hold the tags of a create as they hold a tag request.
    for (const statement of guard.filter((candidate) => [STAYS, OWN_VALUE, TENANT_PRINCIPAL_ONLY, ONE_SPELLING].includes(candidate.Sid))) {
      expect(statement.Resource).toEqual([...TENANT_TAG_GUARD_RESOURCES]);
      for (const family of [RUNTIME_FAMILY, GATEWAY_FAMILY, ENDPOINT_FAMILY]) {
        expect([statement.Resource].flat().some((pattern) => arnLikeMatch(pattern, family))).toBe(true);
      }
    }
    // The fifth statement and the create statement stand on every resource.
    for (const statement of guard.filter((candidate) => [SET_IN_ONE_SPELLING, CREATES_OWN].includes(candidate.Sid))) {
      expect(statement.Resource).toBe("*");
    }
  });

  it("holds the tenant tag of a Tool Gateway as it holds a Runtime's", () => {
    expect([...TENANT_TAG_GUARD_RESOURCES]).toEqual([
      "arn:aws:bedrock-agentcore:*:*:runtime/*",
      "arn:aws:bedrock-agentcore:*:*:gateway/*",
    ]);
    // Every tag request of the table on a Runtime, put to a Gateway that carries the same tag:
    // the same statements refuse it.
    const onRuntime = cases.filter((item) => item.on === "runtime" && [TAG, UNTAG].includes(item.action));
    expect(onRuntime.length).toBeGreaterThanOrEqual(60);
    for (const item of onRuntime) {
      expect(refusedBy(guard, { ...requestOf(item), resource: GATEWAY })).toEqual(item.refusedBy);
    }
    // The statements as they stood before, on Runtimes only, refused none of it on a Gateway: a
    // principal of another tenant could set, remove or re-spell the tag that decides who reads it.
    const runtimesOnly = guard.map((statement) => ({
      ...statement,
      Resource: [statement.Resource].flat().filter((resource) => !resource.includes(":gateway/")),
    }));
    const taken = setsTenant(TAG, GATEWAY, "tenant-b", { principal: "tenant-b", carries: "tenant-a" });
    const stripped = removesTenant(GATEWAY, { principal: "tenant-b", carries: "tenant-a" });
    expect(refusedBy(runtimesOnly, taken)).toEqual([]);
    expect(refusedBy(runtimesOnly, stripped)).toEqual([]);
    expect(refusedBy(guard, taken)).toEqual([STAYS]);
    expect(refusedBy(guard, stripped)).toEqual([STAYS]);
    // Twin: the Gateway's own tenant sets its tenant again, and other tags are nobody's business.
    expect(refusedBy(guard, setsTenant(TAG, GATEWAY, "tenant-a", { principal: "tenant-a", carries: "tenant-a" }))).toEqual([]);
    // No other AgentCore resource is named: who sets or removes the tag of a Memory or of a harness is not held.
    expect(refusedBy(guard, { ...taken, resource: GUARD_CASES.resources.memory })).toEqual([]);
    expect(refusedBy(guard, { ...taken, resource: GUARD_CASES.resources.harness })).toEqual([]);
    expect(refusedBy(guard, { ...stripped, resource: GUARD_CASES.resources.memory })).toEqual([]);
  });

  it("refuses a principal without a tenant that changes or removes a tag that is there, and names that principal with Null", () => {
    const third = guard.filter((statement) => statement.Sid === TENANT_PRINCIPAL_ONLY);
    const first = guard.filter((statement) => statement.Sid === STAYS);
    const untagged = cases.filter((item) => item.refusedBy.includes(TENANT_PRINCIPAL_ONLY));
    expect(untagged.map((item) => item.name)).toEqual([
      "a principal without a tenant removes the tag",
      "a principal without a tenant removes the tenant tag of a Gateway",
      "a principal without a tenant changes the tag of a Runtime that names a tenant",
      "a principal without a tenant changes the tenant tag of a Gateway",
      "an endpoint's tags on its Runtime, which names another tenant: a principal without a tenant",
      "a principal without a tenant gives a tenant to a Runtime whose tenant tag is there with an empty value",
    ]);
    for (const item of untagged) {
      expect(item.principal).toBeNull();
      expect(item.resource).not.toBeNull();
      // It removes the tag, or sets another value than the one that is there. A tag with an empty value is there.
      expect(item.tags?.[GUARD_CASES.tagKey]).not.toBe(item.resource);
      expect(refusedBy(third, requestOf(item))).toEqual([TENANT_PRINCIPAL_ONLY]);
      // By the documented rule the first statement refuses the same request as well.
      expect(refusedBy(first, requestOf(item))).toEqual([STAYS]);
    }
    // The refusal does not rest on how IAM treats a principal tag variable that has no value: the third statement
    // names that principal with Null. The one variable it holds is the resource's tag, beside the condition that the
    // resource carries it.
    expect(JSON.stringify(third)).not.toContain("${aws:PrincipalTag/");
    expect(third[0].Condition!.Null).toEqual({ [PRINCIPAL_TAG]: "true", [RESOURCE_TAG]: "false" });
    expect(third[0].Condition!.StringNotEquals).toEqual({ [REQUEST_TAG]: "${aws:ResourceTag/tenant-id}" });
    // Twins: it binds no principal that carries a tenant, and no request on a resource that names none.
    for (const item of cases.filter((candidate) => candidate.principal !== null || (candidate.resource === null && candidate.carries === undefined))) {
      expect(refusedBy(third, requestOf(item))).toEqual([]);
    }
    // Nor a tag request whose tenant is the one the resource carries: the value that is there sent again, and the tag
    // request of a create, which names the family taken literally (or a Runtime's endpoints) and carries the tag it
    // asks for. There the two statements would refuse the principal that assigns tenants.
    const sameTenant = cases.filter(
      (item) => item.action === TAG && item.principal === null && item.resource !== null && item.tags?.[GUARD_CASES.tagKey] === item.resource,
    );
    expect(sameTenant.map((item) => item.on).sort()).toEqual([
      "gateway",
      "gateway-family",
      "runtime",
      "runtime",
      "runtime",
      "runtime",
      "runtime",
      "runtime-endpoint-family",
      "runtime-family",
    ]);
    for (const item of sameTenant) {
      expect(refusedBy(third, requestOf(item))).toEqual([]);
      expect(refusedBy(first, requestOf(item))).toEqual([]);
      expect(refusedBy(third.map(withoutTheExemption), requestOf(item))).toEqual([TENANT_PRINCIPAL_ONLY]);
      expect(refusedBy(first.map(withoutTheExemption), requestOf(item))).toEqual([STAYS]);
    }
  });

  it("lets no request bring the tag onto a Runtime or Gateway under another spelling, or take it from a role that way", () => {
    // IAM reads a tag condition key in any spelling. AgentCore keeps `Tenant-Id` beside `tenant-id` as a tag of its
    // own (measured: a Runtime sent both then carried both), so a tag written under another spelling is a second
    // tenant tag for every statement that reads the resource's tag. The statements that compare the request's keys
    // exactly do not see such a request as one about the tag, and the value statement finds the principal's own value.
    const planted = cases.find((item) => item.name === "another tenant adds the tag under another spelling with its own tenant")!;
    expect(planted.tags).toEqual({ "Tenant-Id": "tenant-b" });
    // Two statements refuse it, and each of them alone.
    expect(refusedBy(guard, requestOf(planted))).toEqual([ONE_SPELLING, SET_IN_ONE_SPELLING]);
    expect(refusedBy(without(ONE_SPELLING), requestOf(planted))).toEqual([SET_IN_ONE_SPELLING]);
    expect(refusedBy(without(SET_IN_ONE_SPELLING), requestOf(planted))).toEqual([ONE_SPELLING]);
    expect(refusedBy(without(ONE_SPELLING, SET_IN_ONE_SPELLING), requestOf(planted))).toEqual([]);
    // What the planted tag would be worth. The Runtime would carry tenant-a under `tenant-id` and tenant-b under
    // `Tenant-Id`, and the other tenant would then ask to write the tag as spelled. Measured: IAM reads the tag of a
    // resource that carries both from the spelling that is not the policy's. So the first statement finds the other
    // tenant's own tenant and lets it write the tag as spelled, and the Runtime is taken over.
    const afterwards = (carried: Readonly<Record<string, string>>, principal?: string): GuardRequest =>
      tagRequest(RUNTIME, carried, { "tenant-id": "tenant-b" }, principal);
    const both = { "tenant-id": "tenant-a", "Tenant-Id": "tenant-b" };
    expect(refusedBy(guard, afterwards({ "tenant-id": "tenant-a" }, "tenant-b"))).toEqual([STAYS]);
    expect(refusedBy(guard, afterwards(both, "tenant-b"))).toEqual([]);
    expect(refusedByReading(guard, afterwards(both, "tenant-b"), "the policy's")).toEqual([STAYS]);
    // That is the state the guard does not close: a Runtime or Gateway that carries a second spelling from before
    // the guard. A principal without a tenant tag can set `tenant-id` there to the value the other spelling holds,
    // because for IAM that is the value that is there. The form of commit dc8da49 refused that. Neither was sent:
    // both are read from the statements and from which spelling IAM was measured to read.
    expect(refusedBy(guard, afterwards(both))).toEqual([]);
    expect(refusedBy(SECOND_MEASURED, afterwards(both))).toEqual([STAYS, TENANT_PRINCIPAL_ONLY]);
    // Twin: on a resource that carries the tag in the one spelling, the same principal is refused.
    expect(refusedBy(guard, afterwards({ "tenant-id": "tenant-a" }))).toEqual([STAYS, TENANT_PRINCIPAL_ONLY]);
    // No request the guard binds makes that state: every tag request of the table that names the tag only under
    // another spelling is refused, on a Runtime, on a Gateway, in the tags of a create (on a family) and in those of
    // an endpoint's create, whoever sends it.
    const onlyAnotherSpelling = (item: GuardCase): boolean => {
      const keys = item.keys ?? Object.keys(item.tags ?? {});
      return keys.some((key) => key.toLowerCase() === "tenant-id") && !keys.includes("tenant-id");
    };
    const spelled = cases.filter((item) => [TAG, UNTAG].includes(item.action) && !["harness", "memory"].includes(item.on) && onlyAnotherSpelling(item));
    expect(new Set(spelled.map((item) => item.principal))).toEqual(new Set([null, "tenant-a", "tenant-b"]));
    expect(new Set(spelled.map((item) => item.on))).toEqual(new Set(["runtime", "gateway", "runtime-family", "gateway-family", "runtime-endpoint-family"]));
    expect(spelled.length).toBeGreaterThanOrEqual(14);
    for (const item of spelled) expect(item.refusedBy).toContain(ONE_SPELLING);
    // In the tags of a create it is refused for a tenant principal and for a principal without a tenant alike.
    for (const family of ["runtime-family", "gateway-family"]) {
      expect(new Set(spelled.filter((item) => item.on === family).map((item) => item.principal === null))).toEqual(new Set([true, false]));
    }
    // And every request of the table that sets the tag under another spelling at all, alone or beside the tag, is
    // refused by the fifth statement: a tag request on any AgentCore resource, and a create.
    const setsAnotherSpelling = (item: GuardCase): boolean =>
      Object.keys(item.tags ?? {}).some((key) => key !== GUARD_CASES.tagKey && key.toLowerCase() === GUARD_CASES.tagKey);
    const set = cases.filter((item) => [TAG, ...TENANT_TAG_GUARD_CREATE_ACTIONS].includes(item.action) && setsAnotherSpelling(item));
    // 47 of them hold two spellings of which one is the policy's, or another spelling alone. Four hold three
    // spellings, or two neither of which is the policy's (the fourth measurement).
    expect(set).toHaveLength(51);
    expect(set.filter((item) => item.measured?.startsWith("CS"))).toHaveLength(4);
    expect(new Set(set.map((item) => item.on))).toEqual(
      new Set(["runtime", "gateway", "runtime-family", "gateway-family", "runtime-endpoint-family", "any", "memory", "harness"]),
    );
    expect(new Set(set.map((item) => item.principal))).toEqual(new Set([null, "tenant-a", "tenant-b"]));
    for (const item of set) expect(`${item.name}: ${item.refusedBy.includes(SET_IN_ONE_SPELLING)}`).toBe(`${item.name}: true`);
    // The one other case that statement refuses holds a key that only looks like another spelling.
    expect(cases.filter((item) => item.refusedBy.includes(SET_IN_ONE_SPELLING) && !set.includes(item)).map((item) => item.name)).toEqual([
      "the Runtime's own tenant sets its own tenant with a key beside it that only looks like another spelling",
    ]);
    // Removing is not that statement's business: a resource's own tenant removes both spellings in one request.
    const cleanup = cases.find((item) => item.name === "the Runtime's tenant removes the tag in both spellings")!;
    expect(cleanup.keys).toEqual(["tenant-id", "Tenant-Id"]);
    expect(refusedBy(guard, requestOf(cleanup))).toEqual([]);
    // A role's tag keys are not case sensitive: removing `TENANT-ID` removes the tenant tag.
    const strippedRole = cases.find((item) => item.name === "a tenant principal removes the tenant tag of a role under another spelling")!;
    expect(strippedRole.keys).toEqual(["TENANT-ID"]);
    expect(refusedBy(guard, requestOf(strippedRole))).toEqual([KEEPS_TAG]);
    // Twin: the same statement comparing the keys exactly would let it through.
    const exact = guard.map((statement) =>
      statement.Sid === KEEPS_TAG
        ? {
            ...statement,
            Condition: {
              "ForAnyValue:StringEquals": statement.Condition!["ForAnyValue:StringEqualsIgnoreCase"],
              Null: statement.Condition!.Null,
            },
          }
        : statement,
    );
    expect(refusedBy(exact, requestOf(strippedRole))).toEqual([]);
  });

  it("refuses the tag in two spellings in every placement, most of which the form of commit dc8da49 let through", () => {
    // A tag request that names the tag as spelled and under another spelling, on a Runtime or Gateway of tenant-a.
    const twice = (resource: string, asSpelled: string, other: string, principal: string | undefined = A, otherKey = "Tenant-Id"): GuardRequest =>
      tagRequest(resource, { "tenant-id": A }, { "tenant-id": asSpelled, [otherKey]: other }, principal);
    for (const resource of [RUNTIME, GATEWAY]) {
      // The door of the second measurement: another tenant as spelled, its own tenant under the other spelling. IAM
      // reads the request's tenant from the other spelling, so the value statement found the principal's own tenant,
      // and the spelling statement is silent because the tag as spelled is among the keys. It was allowed, and the
      // resource then carried the other tenant under the key the portal reads.
      const door = twice(resource, B, A);
      expect(refusedBy(SECOND_MEASURED, door)).toEqual([]);
      expect(refusedBy(guard, door)).toEqual([SET_IN_ONE_SPELLING]);
      expect(refusedBy(without(SET_IN_ONE_SPELLING), door)).toEqual([]);
      // Had IAM read the spelling of the policy, the value statement would have refused it. It does not.
      expect(refusedByReading(SECOND_MEASURED, door, "the policy's")).toEqual([OWN_VALUE]);
      // The reverse placement was refused by the value statement, and is refused by two statements now.
      expect(refusedBy(SECOND_MEASURED, twice(resource, A, B))).toEqual([OWN_VALUE]);
      expect(refusedBy(guard, twice(resource, A, B))).toEqual([OWN_VALUE, SET_IN_ONE_SPELLING]);
      // Its own tenant in both spellings passed, and the resource then carried two tags.
      expect(refusedBy(SECOND_MEASURED, twice(resource, A, A))).toEqual([]);
      expect(refusedBy(guard, twice(resource, A, A))).toEqual([SET_IN_ONE_SPELLING]);
      // Another other spelling.
      expect(refusedBy(guard, twice(resource, B, A, A, "tenant-iD"))).toEqual([SET_IN_ONE_SPELLING]);
      expect(refusedBy(guard, twice(resource, B, A, A, "TENANT-ID"))).toEqual([SET_IN_ONE_SPELLING]);
      // Sent by another tenant, and by a principal without a tenant tag.
      expect(refusedBy(guard, twice(resource, B, A, B))).toEqual([OWN_VALUE, SET_IN_ONE_SPELLING]);
      expect(refusedBy(guard, twice(resource, B, A, undefined))).toEqual([SET_IN_ONE_SPELLING]);
      expect(refusedBy(guard, twice(resource, A, A, undefined))).toEqual([SET_IN_ONE_SPELLING]);
      // Twins: the same principal's request in the one spelling.
      expect(refusedBy(guard, setsTenant(TAG, resource, A, { principal: A, carries: A }))).toEqual([]);
      expect(refusedBy(guard, setsTenant(TAG, resource, A, { carries: A }))).toEqual([]);
    }
    // In a create, each half of it.
    for (const [action, family] of MEASURED_CREATES) {
      const door = createOf(action, family, { "tenant-id": B, "Tenant-Id": A }, A);
      expect(door).toHaveLength(2);
      // The tag request carries both spellings as the resource's own, and IAM reads that tag from the other one too.
      expect(door[1].context).toMatchObject({ [RESOURCE_TAG]: B, "aws:ResourceTag/Tenant-Id": A });
      expect(door.map((request) => refusedBy(SECOND_MEASURED, request))).toEqual([[], []]);
      expect(door.map((request) => refusedBy(guard, request))).toEqual([[SET_IN_ONE_SPELLING], [SET_IN_ONE_SPELLING]]);
      // The reverse placement.
      expect(refusedByAny(guard, createOf(action, family, { "tenant-id": A, "Tenant-Id": B }, A))).toEqual([OWN_VALUE, SET_IN_ONE_SPELLING, CREATES_OWN]);
      // A principal without a tenant tag could create a resource that carries both.
      const assigned = createOf(action, family, { "tenant-id": A, "Tenant-Id": B });
      expect(refusedByAny(SECOND_MEASURED, assigned)).toEqual([]);
      expect(refusedByAny(guard, assigned)).toEqual([SET_IN_ONE_SPELLING]);
      // Twins: the same create in the one spelling.
      expect(refusedByAny(guard, createOf(action, family, { "tenant-id": A }, A))).toEqual([]);
      expect(refusedByAny(guard, createOf(action, family, { "tenant-id": A }))).toEqual([]);
    }
    // The cases of the table that hold two spellings: every placement that was measured. Each is refused. The fifth
    // statement refuses each but the one on a role: it names no IAM action, and the principal tag statement holds
    // the value there. (IAM does not take a role or a session with one key in two spellings at all.)
    const severalSpellings = cases.filter((item) => tenantTagsOf(item).length > 1);
    expect(severalSpellings).toHaveLength(35);
    for (const item of severalSpellings) {
      expect(`${item.name}: ${item.refusedBy.includes(SET_IN_ONE_SPELLING)}`).toBe(`${item.name}: ${item.action.startsWith("bedrock-agentcore:")}`);
    }
    expect(severalSpellings.filter((item) => !item.refusedBy.includes(SET_IN_ONE_SPELLING)).map((item) => [item.action, item.refusedBy])).toEqual([
      ["iam:TagRole", [NAMES_OWN]],
    ]);
    // 31 of them hold two spellings of which one is the policy's: the placements of the second and of the third
    // measurement. 23 of those passed in the form of commit dc8da49.
    const twoSpellings = severalSpellings.filter((item) => !item.measured?.startsWith("CS"));
    expect(twoSpellings).toHaveLength(31);
    for (const item of twoSpellings) expect(tenantTagsOf(item).map(([key]) => key).filter((key) => key === GUARD_CASES.tagKey)).toHaveLength(1);
    const passed = twoSpellings.filter((item) => refusedBy(SECOND_MEASURED, requestOf(item)).length === 0);
    expect(passed).toHaveLength(23);
    expect(new Set(passed.map((item) => item.on))).toEqual(new Set(["runtime", "gateway", "runtime-family", "gateway-family", "any"]));

    // Three spellings, and two of which neither is the policy's: the four requests of the fourth measurement (CS1 to
    // CS4), sent by a Runtime's own tenant with its own value under each spelling, and with another tenant's value
    // under one of them. Each was refused. A live answer names no statement, so which value IAM reads for such a
    // request is still not known: the model reads it once for each value, and the answer of the table is what
    // refuses it whichever is read. That is a spelling statement each time, on the keys alone.
    const spelled = (tags: Readonly<Record<string, string>>): GuardRequest => tagRequest(RUNTIME, { "tenant-id": A }, tags, A);
    const steps: readonly (readonly [string, GuardRequest, string[], string[]])[] = [
      ["CS1", spelled({ "Tenant-Id": A, "TENANT-ID": A }), [ONE_SPELLING, SET_IN_ONE_SPELLING], [ONE_SPELLING, SET_IN_ONE_SPELLING]],
      ["CS2", spelled({ "Tenant-Id": B, "TENANT-ID": A }), [ONE_SPELLING, SET_IN_ONE_SPELLING], [OWN_VALUE, ONE_SPELLING, SET_IN_ONE_SPELLING]],
      ["CS3", spelled({ "tenant-id": A, "Tenant-Id": A, "TENANT-ID": A }), [SET_IN_ONE_SPELLING], [SET_IN_ONE_SPELLING]],
      ["CS4", spelled({ "tenant-id": B, "Tenant-Id": A, "TENANT-ID": A }), [SET_IN_ONE_SPELLING], [OWN_VALUE, SET_IN_ONE_SPELLING]],
    ];
    for (const [step, request, whicheverIsRead, underSomeReading] of steps) {
      expect(`${step}: ${refusedBy(guard, request).join()}`).toBe(`${step}: ${whicheverIsRead.join()}`);
      expect(`${step}: ${refusedUnderSomeReading(guard, request).join()}`).toBe(`${step}: ${underSomeReading.join()}`);
      // Refused whichever value is read, which is all the measurement can show.
      expect(refusedBy(guard, request).length).toBeGreaterThan(0);
      const item = cases.find((candidate) => candidate.measured === step)!;
      expect(requestOf(item)).toEqual(request);
      expect(item.refusedBy).toEqual(whicheverIsRead);
      // Without the fifth statement only the requests that leave the key itself out are refused.
      expect(refusedBy(without(SET_IN_ONE_SPELLING), request)).toEqual(whicheverIsRead.filter((sid) => sid !== SET_IN_ONE_SPELLING));
    }
    // With one value under every spelling there is nothing to choose, and the two answers are one.
    expect(readingsOf(steps[0][1].context)).toHaveLength(1);
    expect(readingsOf(steps[2][1].context)).toHaveLength(1);
    // With two values the request has two readings. Under the one that reads the other tenant's value, the value
    // statement refuses it as well: that statement is not in the answer of the table, because it does not refuse the
    // request whichever value is read.
    expect(readingsOf(steps[1][1].context).map((chosen) => chosen.get("aws:requesttag/tenant-id"))).toEqual([B, A]);
    expect(readingsOf(steps[3][1].context).map((chosen) => chosen.get("aws:requesttag/tenant-id"))).toEqual([B, A]);
    // In the form of commit dc8da49, which held no fifth statement: the first two were refused by the spelling
    // statement, the third passed, and what became of the fourth depends on the value IAM reads.
    expect(steps.map(([, request]) => refusedBy(SECOND_MEASURED, request))).toEqual([[ONE_SPELLING], [ONE_SPELLING], [], []]);
    expect(steps.map(([, request]) => refusedUnderSomeReading(SECOND_MEASURED, request))).toEqual([[ONE_SPELLING], [OWN_VALUE, ONE_SPELLING], [], [OWN_VALUE]]);
    // Twin (CS5): the key in its one spelling.
    expect(refusedBy(guard, spelled({ "tenant-id": A }))).toEqual([]);
    // A request for which the reading was measured has one answer: every reading of it is the same.
    const door = twice(RUNTIME, B, A);
    expect(readingsOf(door.context)).toHaveLength(2);
    expect(refusedUnderSomeReading(guard, door)).toEqual(refusedBy(guard, door));
    expect(refusedUnderSomeReading(SECOND_MEASURED, door)).toEqual([]);
    // Asked for the one value of a key whose reading was not measured, the model still has no answer.
    expect(() => contextValue(steps[3][1].context, REQUEST_TAG)).toThrow(/in 3 spellings, of which 1 is the policy's/);
    expect(() => contextValue(steps[1][1].context, REQUEST_TAG)).toThrow(/in 2 spellings, of which 0 is the policy's/);
  });

  it("refuses every other spelling of the key beside the key itself, and a key that only looks like one beside the tag only", () => {
    const spellings = spellingsOf("tenant-id");
    expect(new Set(spellings).size).toBe(256);
    const others = spellings.filter((spelling) => spelling !== "tenant-id");
    expect(others).toHaveLength(255);
    // The 255 requests of the live measurement: a Runtime's own tenant sends its own tenant under the key and under
    // one other spelling. The value is the principal's own and the resource's own and the key itself is among the
    // keys, so no statement but the fifth can refuse.
    const beside = (key: string, value: string = A): GuardRequest => tagRequest(RUNTIME, { "tenant-id": A }, { "tenant-id": A, [key]: value }, A);
    for (const spelling of others) {
      expect(`${spelling}: ${refusedBy(guard, beside(spelling)).join()}`).toBe(`${spelling}: ${SET_IN_ONE_SPELLING}`);
      expect(`${spelling}: ${refusedBy(without(SET_IN_ONE_SPELLING), beside(spelling)).join()}`).toBe(`${spelling}: `);
      // Alone, the fourth statement refuses it as well.
      const alone = tagRequest(RUNTIME, { "tenant-id": A }, { [spelling]: A }, A);
      expect(`${spelling}: ${refusedBy(guard, alone).join()}`).toBe(`${spelling}: ${[ONE_SPELLING, SET_IN_ONE_SPELLING].join()}`);
    }
    // Twin: the key alone.
    expect(refusedBy(guard, tagRequest(RUNTIME, { "tenant-id": A }, { "tenant-id": A }, A))).toEqual([]);
    // Each pattern refuses the spellings whose first letter that differs is its own, and each is needed: a spelling
    // matches one pattern only.
    const fifth = guard.find((statement) => statement.Sid === SET_IN_ONE_SPELLING)!;
    const patterns = fifth.Condition!["ForAnyValue:StringLike"]["aws:TagKeys"] as readonly string[];
    expect(patterns).toEqual(tenantTagOtherSpellingPatterns());
    expect(patterns).toHaveLength(8);
    patterns.forEach((pattern, index) => {
      const withOnePattern: GuardStatement[] = [{ ...fifth, Condition: { ...fifth.Condition, "ForAnyValue:StringLike": { "aws:TagKeys": [pattern] } } }];
      const refused = others.filter((spelling) => refusedBy(withOnePattern, beside(spelling)).length > 0);
      expect(`${pattern}: ${refused.length}`).toBe(`${pattern}: ${2 ** (7 - index)}`);
    });
    // The cases of the table hold one request for each pattern, and the key in upper case.
    const eachPattern = cases.filter((item) => item.name.startsWith("the Runtime's own tenant sets its own tenant under both spellings: "));
    expect(eachPattern.map((item) => item.name.split(": ")[1])).toEqual([
      "Tenant-id",
      "tEnant-id",
      "teNant-id",
      "tenAnt-id",
      "tenaNt-id",
      "tenanT-id",
      "tenant-Id",
      "tenant-iD",
      "TENANT-ID",
    ]);
    for (const item of eachPattern) {
      expect(requestOf(item)).toEqual(beside(item.name.split(": ")[1]));
      expect(item.refusedBy).toEqual([SET_IN_ONE_SPELLING]);
    }

    // What the fifth statement also refuses: a key that is no spelling of the tag and matches one of its patterns.
    // `Target-Id` has nine characters, the hyphen in the seventh place and an upper-case T: `T?????-??`. Beside the
    // tag it is refused; in lower case it passes; without the tag beside it, it passes, in a tag request and in an
    // untag request.
    const untags = (key: string): GuardRequest => ({ action: UNTAG, resource: RUNTIME, context: { [PRINCIPAL_TAG]: A, [RESOURCE_TAG]: A, "aws:TagKeys": [key] } });
    const withoutTheTag = tagRequest(RUNTIME, { "tenant-id": A }, { "Target-Id": "x" }, A);
    expect(refusedBy(guard, beside("Target-Id", "x"))).toEqual([SET_IN_ONE_SPELLING]);
    expect(refusedBy(guard, beside("target-id", "x"))).toEqual([]);
    expect(refusedBy(guard, withoutTheTag)).toEqual([]);
    expect(refusedBy(guard, untags("target-id"))).toEqual([]);
    expect(refusedBy(guard, untags("Target-Id"))).toEqual([]);
    // The condition that the request names the tag in some spelling is what keeps the patterns from such a request.
    const patternsAlone: GuardStatement[] = [{ ...fifth, Condition: { "ForAnyValue:StringLike": fifth.Condition!["ForAnyValue:StringLike"] } }];
    expect(refusedBy(patternsAlone, withoutTheTag)).toEqual([SET_IN_ONE_SPELLING]);
    // Keys that match no pattern pass beside the tag: another length, another separator, lower case.
    for (const key of ["tenant-id-2", "Tenant", "TenantId", "Tenant_Id", "team", "cost-centre", "tarGet"]) {
      expect(`${key}: ${refusedBy(guard, beside(key, "x")).join()}`).toBe(`${key}: `);
    }
    // The form of commit dc8da49 refused none of these requests.
    expect(refusedBy(SECOND_MEASURED, beside("Target-Id", "x"))).toEqual([]);
    expect(refusedBy(SECOND_MEASURED, beside("TENANT-ID"))).toEqual([]);
  });

  it("holds a harness's create as it was measured, and the spelling of a tag that is set on a Memory or on a harness", () => {
    const create = (tags: Readonly<Record<string, string>>, principal?: string): GuardRequest[] =>
      harnessCreateOf(HARNESS_FAMILY, RUNTIME_FAMILY, tags, principal);
    // The steps of the measurement: a tenant principal for another tenant, a principal without a tenant for a tenant,
    // a tenant principal for its own tenant and without the tenant tag, and the tag in two spellings.
    expect(refusedByAny(guard, create({ "tenant-id": B }, A))).toEqual([OWN_VALUE, CREATES_OWN]);
    expect(refusedByAny(guard, create({ "tenant-id": B }))).toEqual([]);
    expect(refusedByAny(guard, create({ "tenant-id": A }, A))).toEqual([]);
    expect(refusedByAny(guard, create({ team: "travel" }, A))).toEqual([]);
    const door = create({ "tenant-id": B, "Tenant-Id": A }, A);
    expect(door.map((request) => refusedBy(guard, request))).toEqual([[SET_IN_ONE_SPELLING], [SET_IN_ONE_SPELLING], [SET_IN_ONE_SPELLING]]);
    expect(refusedByAny(SECOND_MEASURED, door)).toEqual([]);
    // No statement names a harness or a Memory. The two that stand on every resource see a harness's create.
    expect(JSON.stringify(guard)).not.toMatch(/:(harness|memory)\//);
    expect(guard.filter((statement) => statement.Resource === "*" && [statement.Action].flat().includes(CREATE_HARNESS)).map((statement) => statement.Sid)).toEqual([
      SET_IN_ONE_SPELLING,
      CREATES_OWN,
    ]);
    // The table asks about a harness's create on every resource. On `harness/*`, which a refusal was measured to
    // name, each of those cases has the same answer.
    const harnessCases = cases.filter((item) => item.action === CREATE_HARNESS);
    expect(harnessCases).toHaveLength(5);
    for (const item of harnessCases) {
      expect(item.on).toBe("any");
      expect(refusedBy(guard, { ...requestOf(item), resource: HARNESS_FAMILY })).toEqual(item.refusedBy);
    }
    // What the guard does not hold: who sets or removes the tag of a harness that exists or of a Memory, in the one
    // spelling. Under another spelling it is refused there as well, by the fifth statement and by no other.
    for (const resource of [GUARD_CASES.resources.harness, GUARD_CASES.resources.memory]) {
      expect(refusedBy(guard, setsTenant(TAG, resource, B, { principal: B, carries: A }))).toEqual([]);
      expect(refusedBy(guard, removesTenant(resource, { principal: B, carries: A }))).toEqual([]);
      const spelled = tagRequest(resource, { "tenant-id": B }, { "Tenant-Id": B }, B);
      expect(refusedBy(guard, spelled)).toEqual([SET_IN_ONE_SPELLING]);
      expect(refusedBy(SECOND_MEASURED, spelled)).toEqual([]);
    }
    for (const name of ["a tenant principal tags a Memory under another spelling", "a tenant principal tags a harness that exists under another spelling"]) {
      expect(cases.find((item) => item.name === name)!.refusedBy).toEqual([SET_IN_ONE_SPELLING]);
    }
    for (const name of ["a tenant principal tags a Memory with another tenant", "a tenant principal tags a harness that exists with another tenant"]) {
      expect(cases.find((item) => item.name === name)!.refusedBy).toEqual([]);
    }
  });

  it("lets no tenant principal give a tenant to a Runtime or Gateway that names none, and lets a principal without a tenant do it", () => {
    // A resource that carries no tenant tag is not claimed by a tenant: the owner's decision. A
    // principal without a tenant tag assigns tenants, to a resource as to a role, so it is the
    // one that can give such a resource its tenant.
    const claims = cases.filter(
      (item) =>
        ["runtime", "gateway"].includes(item.on) &&
        item.action === TAG &&
        item.resource === null &&
        item.tags?.[GUARD_CASES.tagKey] !== undefined,
    );
    const byTenant = claims.filter((item) => item.principal !== null);
    const byAssigner = claims.filter((item) => item.principal === null);
    // Three on a Runtime and one on a Gateway are of the first measurements. The other two are the tag request that
    // the fourth measurement sent beside each untag request: the tenant a resource was just assigned to sets its own
    // value again, while authorization does not yet see the tag.
    expect(byTenant.map((item) => item.on).sort()).toEqual(["gateway", "gateway", "runtime", "runtime", "runtime"]);
    expect(byAssigner.map((item) => item.on).sort()).toEqual(["gateway", "runtime", "runtime"]);
    for (const item of byTenant) expect(item.refusedBy).toContain(NO_CLAIM);
    for (const item of byAssigner) expect(item.refusedBy).toEqual([]);
    // Without the claim statement a tenant principal would take what names no tenant as its own.
    for (const item of byTenant.filter((candidate) => candidate.tags![GUARD_CASES.tagKey] === candidate.principal)) {
      expect(refusedBy(without(NO_CLAIM), requestOf(item))).toEqual([]);
    }
    // The statement binds a tag request and an untag request that name the tag, on a resource without the tag, by a
    // principal with one. It named the tag request alone until the fourth measurement.
    const claim = guard.find((statement) => statement.Sid === NO_CLAIM)!;
    expect(claim.Action).toEqual([TAG, UNTAG]);
    expect(claim.Condition).toEqual({
      "ForAnyValue:StringEquals": { "aws:TagKeys": ["tenant-id"] },
      Null: { [PRINCIPAL_TAG]: "false", [RESOURCE_TAG]: "true" },
    });
    // The cases it refuses: a tag request, an untag request, and no other action; by a principal that carries a
    // tenant; where the resource names none.
    const claimed = cases.filter((item) => item.refusedBy.includes(NO_CLAIM));
    expect(claimed.filter((item) => item.action === TAG)).toHaveLength(7);
    expect(claimed.filter((item) => item.action === UNTAG)).toHaveLength(9);
    expect(claimed).toHaveLength(16);
    for (const item of claimed) {
      expect(item.principal).not.toBeNull();
      expect(item.resource).toBeNull();
      expect(["runtime", "gateway", "runtime-endpoint"]).toContain(item.on);
    }
  });

  it("cannot tell a session that was tagged from outside the account, and keeps it from taking a resource over", () => {
    // What the guard does not close. Tenant A creates or re-trusts a role for a principal outside
    // the account, and that caller assumes it with the session tag tenant-id = tenant-b. A session
    // tag wins over the role's tag, and this policy is not evaluated for a caller of another
    // account or for a federated sign-in. The session is then a principal of tenant B here.
    const stripped = removesTenant(RUNTIME, { principal: "tenant-b", carries: "tenant-b" });
    expect(refusedBy(guard, stripped)).toEqual([]);
    const mislabelled = setsTenant(TENANT_TAG_GUARD_CREATE_ACTIONS[0], "*", "tenant-b", { principal: "tenant-b" });
    expect(refusedBy(guard, mislabelled)).toEqual([]);
    // The caller is not a principal this policy binds: in the model, one without the tag.
    const outside: GuardRequest = {
      action: "sts:TagSession",
      resource: GUARD_CASES.resources.role,
      context: { "aws:TagKeys": ["tenant-id"], [REQUEST_TAG]: "tenant-b" },
    };
    expect(refusedBy(guard, outside)).toEqual([]);
    // Twin: the same session tag passed by a tenant principal of the account is refused.
    expect(refusedBy(guard, { ...outside, context: { ...outside.context, [PRINCIPAL_TAG]: "tenant-a" } })).toEqual([NAMES_OWN]);
    // What it cannot do is take the Runtime over. Once the tag is gone the Runtime names no
    // tenant, and no tenant principal gives it one: not tenant A as itself, not the session.
    expect(refusedBy(guard, setsTenant(TAG, RUNTIME, "tenant-a", { principal: "tenant-a" }))).toEqual([NO_CLAIM]);
    expect(refusedBy(guard, setsTenant(TAG, RUNTIME, "tenant-a", { principal: "tenant-b" }))).toEqual([OWN_VALUE, NO_CLAIM]);
    expect(refusedBy(guard, setsTenant(TAG, RUNTIME, "tenant-b", { principal: "tenant-b" }))).toEqual([NO_CLAIM]);
    // A principal without a tenant tag gives the Runtime its tenant back.
    expect(refusedBy(guard, setsTenant(TAG, RUNTIME, "tenant-b"))).toEqual([]);
    // The texts that tell an operator what "attached" means say so.
    const description = scp14TenantTagGuard().description;
    expect(description).toContain("binds requests of the account's own principals");
    expect(description).toContain("cannot refuse a session that was tagged from outside the account");
    expect(description.length).toBeLessThanOrEqual(512);
    const source = fs.readFileSync(path.join(__dirname, "..", "..", "packages", "organizations", "src", "scps", "scp-14-tenant-tag-guard.ts"), "utf8");
    const notClosed = source
      .slice(source.indexOf(" * What it does not close:"), source.indexOf(" * Copyright"))
      .replace(/\s*\n \*\s*/g, " ");
    expect(notClosed).toContain("A session tag wins over a role's tag");
    expect(notClosed).toContain("resource control policy on `sts:TagSession`");
    // And the other way a tenant acts as a principal without a tenant: through a role that
    // carries none, such as an execution role that several tenants deploy through.
    expect(notClosed).toContain("a CloudFormation execution role without a tenant tag that tenants deploy through");
    // What the measured set gives up, and what it still does not hold, is said there as well.
    expect(notClosed).toContain("already carries the tag in two spellings");
    expect(notClosed).toContain("A key that only looks like another spelling");
    expect(notClosed).toContain("may send again the value a Runtime or Gateway already has");
    // What the fourth measurement found is said there too: the late change, for longer than two minutes; why the
    // claim statement names the removal, and what that costs; and that a change of the policy is seen late as well.
    // Beside the fourth measurement's longest late answer stands the attachment run's.
    expect(notClosed).toContain("A change of the tag is seen late, and for longer than two minutes.");
    expect(notClosed).toContain("244.5 seconds after an assignment in the fourth");
    expect(notClosed).toContain("up to 292.6 seconds after a change of the tag");
    expect(notClosed).toContain("That is why the claim statement names the removal");
    expect(notClosed).toContain("A tenant principal no longer removes a tenant tag where IAM sees none.");
    expect(notClosed).toContain("the resource's own tenant is refused as well");
    expect(notClosed).toContain("A change of the policy is seen late as well");
    expect(notClosed).not.toContain("about two minutes");
    // The header no longer calls a request with two spellings open, and no longer says that nothing was measured
    // about which spelling IAM reads.
    const header = source.slice(0, source.indexOf(" * Copyright")).replace(/\s*\n \*\s*/g, " ");
    expect(header).not.toContain("neither documented nor measured");
    // It says once that the statements were measured inside a service control policy, in one run, and no longer that
    // they were not. When another attachment is on record, this sentence changes with the ones of the documents.
    expect(header).toContain("Measured inside an SCP, once, on 2026-12-01");
    expect(header).not.toContain("Not measured: the statements");
    expect(header.match(/inside an SCP|without an SCP|Nothing was attached|has not been attached|not been validated/g)).toEqual(["inside an SCP"]);
    // What that run showed stands with it, and so does what it left open.
    expect(header).toContain("Of the 175 steps of the matrix, 93 were refused, 78 allowed and 4 not taken by the service, and none differs from what the statements say");
    expect(header).toContain("Not measured with the guard attached: how soon a new session is bound after an attachment");
    // The four measurements, each by its statements, and the figures of the fourth.
    expect(header).toContain("Measured four times on 2026-11-30");
    expect(header).toContain("the third of ten statements that differ from the ones this module renders now in one action: the claim statement named `TagResource` alone");
    expect(header).toContain("486 requests and 486 refusals");
    expect(header).toContain("281 of 281 refused, no tag seen at 56 moments, the last 244.5 seconds after the assignment");
    expect(header).toContain("left the tenant tag of the Runtime the harness manages as it was");
    expect(header).not.toContain("Measured three times");
  });

  it("binds only a tenant principal with the principal tag statements, and leaves them out when switched off", () => {
    const resourceOnly = tenantTagGuardStatements({ protectPrincipalTenantTag: false }) as unknown as GuardStatement[];
    expect(resourceOnly.map((statement) => statement.Sid)).toEqual([...TENANT_TAG_GUARD_RESOURCE_SIDS]);
    for (const item of cases) {
      const resourceSids = item.refusedBy.filter((sid) => TENANT_TAG_GUARD_RESOURCE_SIDS.includes(sid));
      expect(refusedBy(resourceOnly, requestOf(item))).toEqual(resourceSids);
      // The principal tag statements never refuse a principal that carries no tenant: that is how tenants are assigned.
      if (item.principal === null) {
        expect(item.refusedBy.filter((sid) => TENANT_TAG_GUARD_PRINCIPAL_SIDS.includes(sid))).toEqual([]);
      }
    }
  });

  it("closes the detour through the principal's own tag, which the resource statements alone leave open", () => {
    const retagItself: GuardRequest = {
      action: "iam:TagRole",
      resource: GUARD_CASES.resources.role,
      context: { [PRINCIPAL_TAG]: "tenant-b", "aws:TagKeys": ["tenant-id"], [REQUEST_TAG]: "tenant-a" },
    };
    const takeTheRuntime = (who: string): GuardRequest => setsTenant(TAG, RUNTIME, who, { principal: who, carries: "tenant-a" });
    // Tenant B cannot take tenant A's Runtime as itself.
    expect(refusedBy(guard, takeTheRuntime("tenant-b"))).toEqual([STAYS]);
    // With only the resource statements it could first name its own role tenant A, and a
    // principal of tenant A passes them.
    const resourceOnly = tenantTagGuardStatements({ protectPrincipalTenantTag: false }) as unknown as GuardStatement[];
    expect(refusedBy(resourceOnly, retagItself)).toEqual([]);
    expect(refusedBy(resourceOnly, takeTheRuntime("tenant-a"))).toEqual([]);
    // The full guard stops the first step.
    expect(refusedBy(guard, retagItself)).toEqual([NAMES_OWN]);
  });
});

/**
 * What the guide shows against what the policy holds: every difference, in words. Empty when the
 * guide shows every statement of the guard, in the order of the policy, each exactly as the policy
 * holds it (the same keys in the same order with the same values).
 */
function guideDifferences(
  guide: readonly Record<string, unknown>[],
  code: readonly Record<string, unknown>[],
): string[] {
  const found: string[] = [];
  const shown = guide.map((statement) => String(statement.Sid));
  const held = code.map((statement) => String(statement.Sid));
  for (const sid of held.filter((name) => !shown.includes(name))) found.push(`the guide does not show ${sid}`);
  for (const sid of shown.filter((name) => !held.includes(name))) found.push(`the guide shows ${sid}, which the policy does not hold`);
  for (const sid of shown.filter((name, index) => shown.indexOf(name) !== index)) found.push(`the guide shows ${sid} twice`);
  for (const statement of guide) {
    const same = code.find((candidate) => candidate.Sid === statement.Sid);
    if (same && JSON.stringify(statement) !== JSON.stringify(same)) found.push(`${String(statement.Sid)} is not the policy's statement`);
  }
  if (found.length === 0 && shown.join() !== held.join()) found.push("the statements are not in the order of the policy");
  return found;
}

describe("SCP-14 tenant-tag guard: the policy and the operator guide", () => {
  // AGENTICAI_GUIDE_FILE names another file to read as the guide, so that a draft of the section
  // can be checked before it replaces the guide's.
  const GUIDE = process.env.AGENTICAI_GUIDE_FILE ?? path.join(__dirname, "..", "..", "docs", "AGENT_FACTORY_PORTAL.md");
  const HEADING = "#### Accounts shared by several tenants";

  /** The statements the guide shows under the heading, as the JSON it prints. */
  function guideStatements(): Record<string, unknown>[] {
    const guide = fs.readFileSync(GUIDE, "utf8");
    const start = guide.indexOf(HEADING);
    expect(start).toBeGreaterThan(-1);
    const rest = guide.slice(start + HEADING.length);
    const next = rest.search(/\n#{1,4} /);
    const section = next === -1 ? rest : rest.slice(0, next);
    const block = /```json\n([\s\S]*?)\n```/.exec(section);
    if (!block) throw new Error(`${HEADING}: the guide no longer shows the guard's statements as JSON.`);
    const parsed: unknown = JSON.parse(block[1]);
    const statements = Array.isArray(parsed) ? parsed : (parsed as { Statement?: unknown }).Statement;
    if (!Array.isArray(statements)) throw new Error(`${HEADING}: expected a list of statements.`);
    return statements as Record<string, unknown>[];
  }

  it("shows every statement of the guard exactly as the policy holds it", () => {
    // What an operator without an organization copies into a permissions boundary, and what
    // anyone reads to know what "attached" means. A guide that showed two of the statements was
    // followed to a guard that another spelling of the key defeats.
    expect(guideDifferences(guideStatements(), tenantTagGuardStatements())).toEqual([]);
    // To the byte: what the guide prints, as one policy document, is the policy that was measured.
    const shown = asPolicy(guideStatements() as unknown as GuardStatement[]);
    expect(shown).toBe(scp14TenantTagGuard().bodyJson);
    expect(shown.length).toBe(3773);
    expect(sha256(shown)).toBe("6239521ee93db1abd5433be638885fa2448173186ae45b3c2fadee644641dcb8");
    // The sixth statement as the guide prints it names both tag actions.
    expect(guideStatements().find((statement) => statement.Sid === "NoTenantPrincipalClaimsWhatNamesNoTenant")?.Action).toEqual([
      "bedrock-agentcore:TagResource",
      "bedrock-agentcore:UntagResource",
    ]);
  });

  it("is not satisfied by a guide that shows some of the statements, another order or a changed one", () => {
    const code = tenantTagGuardStatements() as readonly Record<string, unknown>[];
    const copy = (): Record<string, unknown>[] => JSON.parse(JSON.stringify(code)) as Record<string, unknown>[];
    expect(guideDifferences(copy(), code)).toEqual([]);
    // The first two statements alone: what the guide showed, and what the comparison once accepted.
    expect(guideDifferences(copy().slice(0, 2), code)).toEqual(
      code.slice(2).map((statement) => `the guide does not show ${String(statement.Sid)}`),
    );
    // The seven resource tag statements without the three about a principal's own tag.
    expect(guideDifferences(copy().slice(0, 7), code)).toHaveLength(3);
    expect(guideDifferences([], code)).toHaveLength(code.length);
    // The ten statements of the third measurement, as a guide written from them would print them: the claim statement
    // named the tag request alone, and that one statement is not the policy's.
    const CLAIM = "NoTenantPrincipalClaimsWhatNamesNoTenant";
    const ten = copy().map((statement) => (statement.Sid === CLAIM ? { ...statement, Action: "bedrock-agentcore:TagResource" } : statement));
    expect(asPolicy(ten as unknown as GuardStatement[]).length).toBe(3737);
    expect(guideDifferences(ten, code)).toEqual([`${CLAIM} is not the policy's statement`]);
    // The nine statements the guide printed for the build of commit dc8da49: the fifth is missing, and the first, the
    // third and the claim statement are not the policy's.
    const nine = ten
      .filter((statement) => statement.Sid !== "TheTenantTagIsSetInOneSpellingOnly")
      .map((statement) => {
        if (!["TheTenantTagStaysWithItsTenant", "OnlyATenantPrincipalChangesTheTenantTag"].includes(String(statement.Sid))) return statement;
        const condition = statement.Condition as Record<string, Record<string, unknown>>;
        delete condition.StringNotEquals["aws:RequestTag/tenant-id"];
        if (Object.keys(condition.StringNotEquals).length === 0) delete condition.StringNotEquals;
        return { ...statement, Resource: [...TENANT_TAG_GUARD_CLAIMABLE_RESOURCES] };
      });
    expect(asPolicy(nine as unknown as GuardStatement[]).length).toBe(3163);
    expect(guideDifferences(nine, code)).toEqual([
      "the guide does not show TheTenantTagIsSetInOneSpellingOnly",
      "TheTenantTagStaysWithItsTenant is not the policy's statement",
      "OnlyATenantPrincipalChangesTheTenantTag is not the policy's statement",
      `${CLAIM} is not the policy's statement`,
    ]);
    // The two statements as the guide printed them before the Gateway and the create were held.
    const before = [
      {
        Sid: "TheTenantTagStaysWithItsTenant",
        Effect: "Deny",
        Action: ["bedrock-agentcore:TagResource", "bedrock-agentcore:UntagResource"],
        Resource: "arn:aws:bedrock-agentcore:*:*:runtime/*",
        Condition: {
          "ForAnyValue:StringEquals": { "aws:TagKeys": ["tenant-id"] },
          StringNotEquals: { "aws:ResourceTag/tenant-id": "${aws:PrincipalTag/tenant-id}" },
        },
      },
      {
        Sid: "TheTenantTagIsSetToItsOwnTenant",
        Effect: "Deny",
        Action: "bedrock-agentcore:TagResource",
        Resource: "arn:aws:bedrock-agentcore:*:*:runtime/*",
        Condition: {
          Null: { "aws:RequestTag/tenant-id": "false" },
          StringNotEquals: { "aws:RequestTag/tenant-id": "${aws:PrincipalTag/tenant-id}" },
        },
      },
    ];
    const stale = guideDifferences(before, code);
    expect(stale).toContain("TheTenantTagStaysWithItsTenant is not the policy's statement");
    expect(stale).toContain("TheTenantTagIsSetToItsOwnTenant is not the policy's statement");
    expect(stale).toHaveLength(code.length);
    // Another order, a statement twice, one that is not the policy's, and one with a key moved.
    expect(guideDifferences(copy().reverse(), code)).toEqual(["the statements are not in the order of the policy"]);
    expect(guideDifferences([...copy(), copy()[0]], code)).toEqual([`the guide shows ${String(code[0].Sid)} twice`]);
    expect(guideDifferences([...copy(), { Sid: "SomethingElse", Effect: "Deny" }], code)).toEqual([
      "the guide shows SomethingElse, which the policy does not hold",
    ]);
    const reworded = copy();
    reworded[3] = { Effect: reworded[3].Effect, Sid: reworded[3].Sid, Action: reworded[3].Action, Resource: reworded[3].Resource, Condition: reworded[3].Condition };
    expect(guideDifferences(reworded, code)).toEqual([`${String(code[3].Sid)} is not the policy's statement`]);
    const widened = copy();
    (widened[0].Condition as Record<string, unknown>).Null = undefined;
    expect(guideDifferences(JSON.parse(JSON.stringify(widened)) as Record<string, unknown>[], code)).toEqual([
      `${String(code[0].Sid)} is not the policy's statement`,
    ]);
    // Two keys of one condition in the other order, and one pattern in another case: each is another policy.
    const reordered = copy();
    (reordered[0].Condition as Record<string, unknown>).StringNotEquals = {
      "aws:RequestTag/tenant-id": "${aws:ResourceTag/tenant-id}",
      "aws:ResourceTag/tenant-id": "${aws:PrincipalTag/tenant-id}",
    };
    expect(guideDifferences(reordered, code)).toEqual([`${String(code[0].Sid)} is not the policy's statement`]);
    const respelled = copy();
    ((respelled[4].Condition as Record<string, Record<string, string[]>>)["ForAnyValue:StringLike"]["aws:TagKeys"])[0] = "t?????-??";
    expect(guideDifferences(respelled, code)).toEqual([`${String(code[4].Sid)} is not the policy's statement`]);
  });

  it("is one policy an account can hold next to the others, under the size limit", () => {
    const scp14 = scp14TenantTagGuard();
    expect(scp14.bodyJson.length).toBeLessThanOrEqual(SCP_BODY_SOFT_LIMIT);
    expect(scp14.bodyJson.length).toBeLessThan(SCP_BODY_HARD_LIMIT);
    expect((scp14.body as { Statement: unknown[] }).Statement).toHaveLength(10);
    for (const statement of (scp14.body as { Statement: GuardStatement[] }).Statement) {
      expect(statement.Effect).toBe("Deny");
    }
    // The guide states the number of statements and the size of the policy they make, as they are.
    const size = scp14.bodyJson.length.toLocaleString("en-US");
    expect(size).toBe("3,773");
    const guide = fs.readFileSync(GUIDE, "utf8");
    expect(guide.split("\n").filter((line) => line.startsWith("These are its statements"))).toEqual([
      `These are its statements, all ten (${size} characters as one policy; a service control policy holds ${SCP_BODY_HARD_LIMIT.toLocaleString("en-US")}):`,
    ]);
    // It no longer states the count and the size of the nine statements of the build before as those of the guard,
    // nor the size of the ten of the third measurement.
    expect(guide.includes("all nine")).toBe(false);
    expect(guide.includes("3,163 characters as one policy")).toBe(false);
    expect(guide.includes("3,737")).toBe(false);
  });

  it("says what was measured of these statements, what they give up, what the one attachment showed and what it left open", () => {
    const guide = fs.readFileSync(GUIDE, "utf8");
    const start = guide.indexOf(HEADING);
    const rest = guide.slice(start + HEADING.length);
    const next = rest.search(/\n#{1,4} /);
    const section = next === -1 ? rest : rest.slice(0, next);
    // The statements are the measured set, and the guard was validated attached as a service control policy, once. The
    // section says so once, in this sentence, and in none of the wordings that were true before the attachment run.
    // What the attachment has to show stands after it, with what that run showed, and the other places of the section
    // point there. When another attachment is on record, this sentence and the ones like it change together (the
    // guide, the evidence record, README section 15 and the docs-site copies).
    expect(
      section.includes("**The statements of the guard are the set that was measured, and the guard was validated attached as a service control policy, once.**"),
    ).toBe(true);
    expect(
      section.match(/was validated attached|has not been validated|is not validated|has not been attached|not inside a service control policy|No service control policy was created/g),
    ).toEqual(["was validated attached"]);
    expect(
      section.includes(
        "What the attachment has to show: that AWS Organizations takes this document, which holds a policy variable on a resource tag and `ForAnyValue:StringLike`, as a service control policy",
      ),
    ).toBe(true);
    expect(section.split("the beginning of this section").length - 1).toBe(3);
    // It no longer forbids attaching because of the two defects of the statements before these: they are closed.
    expect(section.includes("Do not attach the guard of this build")).toBe(false);
    expect(/corrects neither|not corrected in this build|neither is corrected/i.test(section)).toBe(false);
    expect(section.includes("both defects of the second measurement are closed")).toBe(true);
    // Twin: the one thing it still tells an operator not to do.
    expect(section.includes("Do not attach the guard to an account with one tenant")).toBe(true);
    // Four measurements, each by the statements it was made of.
    expect(section.includes("The statements were measured four times on 2026-11-30")).toBe(true);
    for (const opening of [
      "The first measurement was of the statements of commit `4b082b8`",
      "The second measurement was of the statements of commit `dc8da49`",
      "The third measurement was of ten statements that differ from the ones shown here in one action: the sixth statement named `bedrock-agentcore:TagResource` alone",
      "The fourth measurement was of those ten statements first, and then of the statements shown here, which are the ones the repository holds now",
    ]) {
      expect(`${opening}: ${section.includes(opening)}`).toBe(`${opening}: true`);
    }
    expect(/measured three times|any of the three runs|The three measurements/.test(section)).toBe(false);
    // What the measured set gives up, with the figures the module makes.
    const scp14 = scp14TenantTagGuard();
    const statements = (scp14.body as { Statement: GuardStatement[] }).Statement;
    const largest = Math.max(...statements.map((statement) => JSON.stringify(statement).length));
    const resourceOnly = scp14TenantTagGuard({ protectPrincipalTenantTag: false }).bodyJson.length;
    const longestKey = [...Array(128).keys()]
      .map((index) => index + 1)
      .filter((length) => {
        try {
          return scp14TenantTagGuard({ tagKey: "t".repeat(length) }).bodyJson.length <= SCP_BODY_HARD_LIMIT;
        } catch {
          return false;
        }
      })
      .pop();
    expect([largest, resourceOnly, longestKey]).toEqual([484, 2951, 27]);
    for (const limit of [
      "A principal without a tenant tag may send again the value a Runtime or Gateway already has",
      "A key that only looks like another spelling.",
      "such as `Target-Id`",
      `It is ${scp14.bodyJson.length.toLocaleString("en-US")} of the ${SCP_BODY_HARD_LIMIT.toLocaleString("en-US")} characters a service control policy holds.`,
      `The largest statement is ${largest} characters, so two more statements of that size fit and a third does not.`,
      `Without the three statements about a principal's own tag the policy is ${resourceOnly.toLocaleString("en-US")} characters.`,
      `A key of nothing but letters fits up to ${longestKey} characters`,
    ]) {
      expect(`${limit}: ${section.includes(limit)}`).toBe(`${limit}: true`);
    }
    expect(scp14.bodyJson.length + 2 * (largest + 1)).toBeLessThanOrEqual(SCP_BODY_HARD_LIMIT);
    expect(scp14.bodyJson.length + 3 * (largest + 1)).toBeGreaterThan(SCP_BODY_HARD_LIMIT);
    // What the fourth measurement found, how the sixth statement closes it, and what that costs, with its figures.
    for (const found of [
      "| Remove the tag of one that names none | Refused | Allowed |",
      "The sixth statement names the removal beside the tag request",
      "A change of the tag is seen late, and for longer than two minutes.",
      "the last answer that did not see a tag came 244.5 seconds after the tag had been assigned, and that is no bound",
      "13.5 seconds after the assignment on a Runtime and 51.0 seconds after it on a Gateway",
      "the same six series of 81 requests each were refused, all 486",
      "the 281 requests of a seventh series, which ran for 420 seconds",
      "A tenant principal can no longer remove a tenant tag where authorization sees none.",
      "the resource's own tenant is refused as well",
      "A principal without a tenant tag is not bound by the sixth statement.",
      "A change of the policy is seen late as well.",
      "a check that passes for one session does not show that the policy binds another",
      "an update of the harness by that tenant and one by the harness's own tenant each left the tenant tag of the harness's Runtime as it was",
      "A tenant tag with an empty value. For IAM such a tag is there",
      "for a request on its own ARN IAM reads the endpoint's own tags as the resource's, not its Runtime's",
      "486 requests, 486 refused",
      "It did not see the tag at 0, 0, 2, 4, 38 and 31 of the 81 moments of the six series",
      "281 of 281 refused, no tag seen at 56 moments, the last 244.5 seconds after the assignment",
      "22 refused, 27 allowed, none differs from what the statements say",
    ]) {
      expect(`${found}: ${section.includes(found)}`).toBe(`${found}: true`);
    }
    // No sentence of the guide still gives two minutes as the time a change of the tag takes to be seen.
    expect(/about two minutes|Wait two minutes/.test(guide)).toBe(false);
    // The portal's rule for a tag in two spellings is said with the build that holds it, and is listed as resting on
    // unit tests.
    expect(section.includes("That rule is in the portal API from commit `bee271a`, one commit after the one that first holds the statements shown here. A portal built from commit `dc8da49` reads the key as it is spelled")).toBe(true);
    const notValidatedLive = guide.slice(guide.indexOf("\n### Not validated live\n"), guide.indexOf("\n### What became of the items earlier releases left open\n"));
    expect(notValidatedLive.includes("- What the portal answers for a Runtime or Tool Gateway whose tags hold the `tenant-id` key in more than one spelling")).toBe(true);
    expect(notValidatedLive.includes("it rests on unit tests")).toBe(true);
    // What is not measured.
    const notMeasured = section.slice(section.indexOf("Not measured in any of the four runs:"));
    expect(section.includes("Not measured in any of the four runs:")).toBe(true);
    for (const item of [
      "- What the attachment has to show, which is listed at the beginning of this section.",
      "- A tag key other than `tenant-id`.",
      "- How long at most a change of the tag can go unseen, and what decides it.",
      "- A resource that already carries the tag in two spellings",
    ]) {
      expect(`${item}: ${notMeasured.includes(item)}`).toBe(`${item}: true`);
    }
    // What the fourth measurement sent is no longer listed there.
    for (const measured of ["on a Runtime endpoint that exists", "three spellings in one request", "a tag with an empty value,"]) {
      expect(`${measured}: ${notMeasured.includes(measured)}`).toBe(`${measured}: false`);
    }
    // The simulator: asked about these statements, with the counts of the cases file as it is.
    const simulated = GUARD_CASES.cases.filter((item) => Object.keys(item.tags ?? {}).filter((key) => key.toLowerCase() === GUARD_CASES.tagKey).length < 2);
    const createsOnAFamily = simulated.filter((item) => (item.action.endsWith(":CreateAgentRuntime") && item.on === "runtime-family") || (item.action.endsWith(":CreateGateway") && item.on === "gateway-family"));
    expect([GUARD_CASES.cases.length - simulated.length, simulated.length, createsOnAFamily.length]).toEqual([35, 170, 8]);
    expect(section.includes(`it agreed with ${simulated.length - createsOnAFamily.length} of the ${simulated.length} cases that hold no tag key in more than one spelling`)).toBe(true);
    expect(section.includes(`for those ${GUARD_CASES.cases.length - simulated.length} requests the live measurement is the only evidence`)).toBe(true);
  });

  it("the model reads a statement the way the guard relies on", () => {
    // The operators, each with the request that must hold and the one that must not.
    const context = { "aws:PrincipalTag/tenant-id": "tenant-a", "aws:TagKeys": ["team", "tenant-id"] };
    expect(conditionHolds("StringEquals", "aws:PrincipalTag/tenant-id", "tenant-a", context)).toBe(true);
    expect(conditionHolds("StringEquals", "aws:ResourceTag/tenant-id", "tenant-a", context)).toBe(false);
    expect(conditionHolds("StringNotEquals", "aws:PrincipalTag/tenant-id", "tenant-b", context)).toBe(true);
    expect(conditionHolds("StringNotEquals", "aws:PrincipalTag/tenant-id", "tenant-a", context)).toBe(false);
    // An absent key, and a variable without a value, satisfy the negated operator and no other.
    expect(conditionHolds("StringNotEquals", "aws:ResourceTag/tenant-id", "tenant-a", context)).toBe(true);
    expect(conditionHolds("StringNotEquals", "aws:PrincipalTag/tenant-id", "${aws:PrincipalTag/missing}", context)).toBe(true);
    expect(conditionHolds("StringEquals", "aws:PrincipalTag/tenant-id", "${aws:PrincipalTag/missing}", context)).toBe(false);
    expect(conditionHolds("StringEquals", "aws:PrincipalTag/tenant-id", "${aws:PrincipalTag/tenant-id}", context)).toBe(true);
    // A variable without a value is not the empty string: a tag whose value is empty still differs from it.
    const emptyTag = { "aws:ResourceTag/tenant-id": "" };
    expect(conditionHolds("StringNotEquals", "aws:ResourceTag/tenant-id", "${aws:PrincipalTag/missing}", emptyTag)).toBe(true);
    expect(conditionHolds("StringEquals", "aws:ResourceTag/tenant-id", "${aws:PrincipalTag/missing}", emptyTag)).toBe(false);
    // A variable on the resource's tag is the value the resource carries (measured): the request that sends it does
    // not differ from it, another value does, and a request without the tag, such as an untag request, does.
    const carried = { "aws:ResourceTag/tenant-id": "tenant-a", "aws:RequestTag/tenant-id": "tenant-a" };
    const there = "${aws:ResourceTag/tenant-id}";
    expect(conditionHolds("StringNotEquals", "aws:RequestTag/tenant-id", there, carried)).toBe(false);
    expect(conditionHolds("StringNotEquals", "aws:RequestTag/tenant-id", there, { ...carried, "aws:RequestTag/tenant-id": "tenant-b" })).toBe(true);
    expect(conditionHolds("StringNotEquals", "aws:RequestTag/tenant-id", there, { "aws:ResourceTag/tenant-id": "tenant-a" })).toBe(true);
    expect(conditionHolds("StringEquals", "aws:RequestTag/tenant-id", there, carried)).toBe(true);
    expect(conditionHolds("StringEquals", "aws:RequestTag/tenant-id", there, { ...carried, "aws:RequestTag/tenant-id": "tenant-b" })).toBe(false);
    // Where the resource carries no such tag the variable has no value, and the negated operator holds (measured).
    expect(conditionHolds("StringNotEquals", "aws:RequestTag/tenant-id", there, { "aws:RequestTag/tenant-id": "tenant-a" })).toBe(true);
    expect(conditionHolds("Null", "aws:ResourceTag/tenant-id", "true", context)).toBe(true);
    expect(conditionHolds("Null", "aws:PrincipalTag/tenant-id", "true", context)).toBe(false);
    expect(conditionHolds("Null", "aws:PrincipalTag/tenant-id", "false", context)).toBe(true);
    // A tag that is there with an empty value is there.
    expect(conditionHolds("Null", "aws:ResourceTag/tenant-id", "false", emptyTag)).toBe(true);
    expect(conditionHolds("ForAnyValue:StringEquals", "aws:TagKeys", ["tenant-id"], context)).toBe(true);
    expect(conditionHolds("ForAnyValue:StringEquals", "aws:TagKeys", ["owner"], context)).toBe(false);
    expect(conditionHolds("ForAnyValue:StringEquals", "aws:RequestTag/x", ["tenant-id"], context)).toBe(false);
    // The keys of a request are compared as written, unless the operator says otherwise.
    const spelled = { "aws:TagKeys": ["team", "Tenant-Id"], "aws:RequestTag/Tenant-Id": "tenant-a" };
    expect(conditionHolds("ForAnyValue:StringEquals", "aws:TagKeys", ["tenant-id"], spelled)).toBe(false);
    expect(conditionHolds("ForAnyValue:StringEqualsIgnoreCase", "aws:TagKeys", ["tenant-id"], spelled)).toBe(true);
    expect(conditionHolds("ForAnyValue:StringEqualsIgnoreCase", "aws:TagKeys", ["owner"], spelled)).toBe(false);
    expect(conditionHolds("ForAnyValue:StringEqualsIgnoreCase", "aws:RequestTag/x", ["tenant-id"], spelled)).toBe(false);
    expect(conditionHolds("ForAllValues:StringNotEquals", "aws:TagKeys", ["tenant-id"], spelled)).toBe(true);
    expect(conditionHolds("ForAllValues:StringNotEquals", "aws:TagKeys", ["tenant-id"], context)).toBe(false);
    // A request that names no tag satisfies ForAllValues, which is why it never stands alone.
    expect(conditionHolds("ForAllValues:StringNotEquals", "aws:TagKeys", ["tenant-id"], {})).toBe(true);
    // A pattern is compared case by case: `?` is exactly one character and `*` any run of them. One value of the key
    // that matches one pattern is enough, and a request that names no tag never matches.
    expect(conditionHolds("ForAnyValue:StringLike", "aws:TagKeys", ["T?????-??"], spelled)).toBe(true);
    expect(conditionHolds("ForAnyValue:StringLike", "aws:TagKeys", ["tE????-??", "tenant-iD"], spelled)).toBe(false);
    expect(conditionHolds("ForAnyValue:StringLike", "aws:TagKeys", ["tE????-??", "T?????-??"], spelled)).toBe(true);
    expect(conditionHolds("ForAnyValue:StringLike", "aws:TagKeys", ["T?????-??"], context)).toBe(false);
    expect(conditionHolds("ForAnyValue:StringLike", "aws:TagKeys", ["t?????-??"], context)).toBe(true);
    expect(conditionHolds("ForAnyValue:StringLike", "aws:TagKeys", ["T?????-??"], { "aws:TagKeys": ["Tenant-Idx"] })).toBe(false);
    expect(conditionHolds("ForAnyValue:StringLike", "aws:TagKeys", ["T*"], { "aws:TagKeys": ["Tenant-Idx"] })).toBe(true);
    expect(conditionHolds("ForAnyValue:StringLike", "aws:TagKeys", ["T?????-??"], { "aws:TagKeys": ["Target-Id"] })).toBe(true);
    expect(conditionHolds("ForAnyValue:StringLike", "aws:TagKeys", ["T?????-??"], {})).toBe(false);
    // The name of a context key is read in any spelling; its value is not.
    expect(conditionHolds("StringEquals", "aws:RequestTag/tenant-id", "tenant-a", spelled)).toBe(true);
    expect(conditionHolds("StringEquals", "aws:RequestTag/tenant-id", "Tenant-A", spelled)).toBe(false);
    expect(conditionHolds("Null", "aws:RequestTag/tenant-id", "false", spelled)).toBe(true);
    expect(() => conditionHolds("ForAllValues:StringEquals", "aws:TagKeys", ["tenant-id"], context)).toThrow(/Unexpected operator/);
    // A key held in two spellings: one value in both is that value; two values are read from the spelling that is
    // not the policy's, which is what was measured, for a tag of the request and for a tag of the resource.
    const twice = { "aws:RequestTag/tenant-id": "tenant-a", "aws:RequestTag/Tenant-Id": "tenant-b" };
    expect(contextValue({ "aws:RequestTag/tenant-id": "tenant-a", "aws:RequestTag/Tenant-Id": "tenant-a" }, "aws:RequestTag/tenant-id")).toBe("tenant-a");
    expect(contextValue(twice, "aws:RequestTag/tenant-id")).toBe("tenant-b");
    expect(contextValue(twice, "aws:RequestTag/tenant-id", "the policy's")).toBe("tenant-a");
    expect(contextValue({ "aws:ResourceTag/tenant-id": "tenant-a", "aws:ResourceTag/Tenant-Id": "tenant-b" }, "aws:ResourceTag/tenant-id")).toBe("tenant-b");
    expect(conditionHolds("StringNotEquals", "aws:RequestTag/tenant-id", "tenant-a", twice)).toBe(true);
    expect(conditionHolds("StringNotEquals", "aws:RequestTag/tenant-id", "tenant-a", twice, "the policy's")).toBe(false);
    // A variable is resolved the same way.
    expect(resolvedValue("${aws:RequestTag/tenant-id}", twice)).toBe("tenant-b");
    expect(resolvedValue("${aws:RequestTag/tenant-id}", twice, "the policy's")).toBe("tenant-a");
    expect(resolvedValue("${aws:RequestTag/tenant-id}", {})).toBeUndefined();
    expect(heldInTwoSpellings({ ...twice, "aws:TagKeys": ["tenant-id", "Tenant-Id"] })).toEqual(["aws:requesttag/tenant-id"]);
    expect(heldInTwoSpellings({ "aws:RequestTag/tenant-id": "tenant-a", "aws:RequestTag/Tenant-Id": "tenant-a" })).toEqual([]);
    // Three spellings, and two of which neither is the policy's, have no one value: which IAM reads was not measured.
    const thrice = { ...twice, "aws:RequestTag/TENANT-ID": "tenant-c" };
    expect(() => contextValue(thrice, "aws:RequestTag/tenant-id")).toThrow(/in 3 spellings, of which 1 is the policy's/);
    expect(() => contextValue({ "aws:RequestTag/Tenant-Id": "tenant-a", "aws:RequestTag/TENANT-ID": "tenant-b" }, "aws:RequestTag/tenant-id")).toThrow(
      /in 2 spellings, of which 0 is the policy's/,
    );
    // Such a key is read once for each of its values. A value that is chosen for it is the one that is read, and a
    // choice is not looked at where the reading was measured.
    expect(readingsOf(thrice).map((reading) => reading.get("aws:requesttag/tenant-id"))).toEqual(["tenant-a", "tenant-b", "tenant-c"]);
    expect(readingsOf({ "aws:RequestTag/tenant-id": "tenant-a", "aws:TagKeys": ["tenant-id"] })).toEqual([new Map()]);
    const chosen = new Map([["aws:requesttag/tenant-id", "tenant-c"]]);
    expect(contextValue(thrice, "aws:RequestTag/tenant-id", "the other", chosen)).toBe("tenant-c");
    expect(resolvedValue("${aws:RequestTag/tenant-id}", thrice, "the other", chosen)).toBe("tenant-c");
    expect(contextValue(twice, "aws:RequestTag/tenant-id", "the other", chosen)).toBe("tenant-b");
    // A statement that compares the value refuses such a request under one reading, and a statement that looks at
    // what the request names refuses it under all. The answer is what refuses it whichever value is read.
    const byValue: GuardStatement = { Sid: "V", Effect: "Deny", Action: "x:Do", Resource: "*", Condition: { StringEquals: { "aws:RequestTag/tenant-id": "tenant-c" } } };
    const byName: GuardStatement = { Sid: "N", Effect: "Deny", Action: "x:Do", Resource: "*", Condition: { Null: { "aws:RequestTag/tenant-id": "false" } } };
    const asked: GuardRequest = { action: "x:Do", resource: "*", context: thrice };
    expect(refusedBy([byValue, byName], asked)).toEqual(["N"]);
    expect(refusedUnderSomeReading([byValue, byName], asked)).toEqual(["V", "N"]);
    // Twin: a request whose reading was measured has one answer under both.
    const measuredReading: GuardRequest = { action: "x:Do", resource: "*", context: twice };
    expect(refusedBy([{ ...byValue, Condition: { StringEquals: { "aws:RequestTag/tenant-id": "tenant-b" } } }, byName], measuredReading)).toEqual(["V", "N"]);
    expect(refusedUnderSomeReading([{ ...byValue, Condition: { StringEquals: { "aws:RequestTag/tenant-id": "tenant-a" } } }, byName], measuredReading)).toEqual(["N"]);
    // A statement on a resource: `*` is any run of characters and `?` exactly one. `*` alone names every resource,
    // the family taken literally included; a pattern that asks for two characters does not name that string.
    const statement = (resource: string): GuardStatement => ({ Sid: "S", Effect: "Deny", Action: "x:Do", Resource: resource });
    const on = (resource: string): GuardRequest => ({ action: "x:Do", resource, context: {} });
    expect(refusedBy([statement("arn:aws:x:*:*:thing/*")], on("arn:aws:x:eu-west-1:444444444444:thing/abc"))).toEqual(["S"]);
    expect(refusedBy([statement("arn:aws:x:*:*:thing/*")], on("arn:aws:x:eu-west-1:444444444444:thing/*"))).toEqual(["S"]);
    expect(refusedBy([statement("arn:aws:x:*:*:thing/*")], on("*"))).toEqual([]);
    expect(refusedBy([statement("*")], on("*"))).toEqual(["S"]);
    expect(refusedBy([statement("arn:aws:x:*:*:thing/??*")], on("arn:aws:x:eu-west-1:444444444444:thing/ab"))).toEqual(["S"]);
    expect(refusedBy([statement("arn:aws:x:*:*:thing/??*")], on("arn:aws:x:eu-west-1:444444444444:thing/*"))).toEqual([]);
    expect(refusedBy([statement("*")], on("arn:aws:x:eu-west-1:444444444444:thing/*"))).toEqual(["S"]);
    // A family under an id, taken literally, is covered by both forms: the endpoints of a Runtime.
    expect(refusedBy([statement("arn:aws:x:*:*:thing/??*")], on("arn:aws:x:eu-west-1:444444444444:thing/abc/part/*"))).toEqual(["S"]);
    expect(refusedBy([statement("arn:aws:x:*:*:thing/*")], on("arn:aws:x:eu-west-1:444444444444:thing/abc/part/*"))).toEqual(["S"]);
  });
});
