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
 * each kind of principal may do, with a create held the way Amazon Bedrock
 * AgentCore was measured to authorize it; and the statements of the
 * operator guide kept equal to the code, every one of them.
 *
 * Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
 * SPDX-License-Identifier: MIT-0
 */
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
 *   - `ForAnyValue:StringEquals` and `ForAnyValue:StringEqualsIgnoreCase`
 *     hold when one value of the key is listed, and never for an absent key;
 *   - `ForAllValues:StringNotEquals` holds when no value of the key is
 *     listed, and for an absent key.
 * The name of a context key is read in any spelling: `aws:RequestTag/tenant-id`
 * is the request tag `Tenant-Id` too ("AWS global condition context keys").
 * The values of `aws:TagKeys` are compared as they are written.
 * A request that holds one tag in two spellings gives IAM two values for one
 * key. The same guide says that the condition matches one spelling or the
 * other, "but not both", and not which. With one value in both there is
 * nothing to choose. With two values the model answers as far as it was
 * measured and no further (2026-11-30, a tag request by a Runtime's own
 * tenant): a request that held its own tenant under the policy's spelling
 * and another tenant under `Tenant-Id` was refused, so IAM did not read the
 * policy's spelling alone. It read the other one, or both. Where those two
 * readings give one answer the model gives it. Where they differ, and for
 * any key that is not a request tag, it has no answer and throws.
 * A statement applies when one of its resources covers the request's: `*` is
 * any run of characters and `?` exactly one. A family taken literally
 * (`.../runtime/*`) is a resource like any other string: a pattern that ends
 * in `*` covers it, a pattern that asks for two characters does not, and `*`
 * alone covers everything.
 * It says what the statements mean. It does not say which keys a service
 * puts into a request, nor which resource it names. For a create that was
 * measured (2026-11-30, a Runtime and a Gateway): the create action and, for
 * its tags, a tag request, both on the family taken literally, the tag
 * request with the request's tags as the resource's own. `createOf` builds a
 * create that way, and the case table holds it that way. The IAM policy
 * simulator answers the single requests of the table (tests/bootstrap, on
 * request).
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

/** Which value is read for a key that the request holds in two spellings with two values. */
type Spelling = "the policy's" | "the other";

/**
 * The value of a context key, whose name IAM reads in any spelling. Undefined when the request does not hold it. For a
 * key held in two spellings: the one value they share, or else the value under the spelling that is asked for.
 */
function contextValue(
  context: GuardRequest["context"],
  key: string,
  spelling: Spelling = "the policy's",
): string | readonly string[] | undefined {
  const held = Object.entries(context).filter(([name]) => name.toLowerCase() === key.toLowerCase());
  if (held.length <= 1) return held[0]?.[1];
  if (new Set(held.map(([, value]) => JSON.stringify(value))).size === 1) return held[0][1];
  const asThePolicySpells = held.filter(([name]) => name === key);
  if (held.length !== 2 || asThePolicySpells.length !== 1) {
    throw new Error(
      `The request holds ${key} in ${held.length} spellings, of which ${asThePolicySpells.length} is the policy's; which value IAM reads there was not measured.`,
    );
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

/** A policy value with its variables resolved, or undefined when one of them has no value. */
function resolvedValue(value: string, context: GuardRequest["context"], spelling: Spelling = "the policy's"): string | undefined {
  let missing = false;
  const text = value.replace(/\$\{([^}]+)\}/g, (_match, key: string) => {
    const actual = contextValue(context, key, spelling);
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
  spelling: Spelling = "the policy's",
): boolean {
  const actual = contextValue(context, key, spelling);
  const expected = [raw].flat().map((value) => resolvedValue(value, context, spelling));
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
    case "ForAllValues:StringNotEquals":
      return actual === undefined || [actual].flat().every((value) => !expected.includes(value));
    default:
      throw new Error(`Unexpected operator in the tenant-tag guard: ${operator}`);
  }
}

/** The Sids of the Deny statements that refuse the request when a key in two spellings is read under one of them. */
function refusedByReading(statements: readonly GuardStatement[], request: GuardRequest, spelling: Spelling): string[] {
  return statements
    .filter(
      (statement) =>
        statement.Effect === "Deny" &&
        [statement.Action].flat().some((action) => arnLikeMatch(action, request.action)) &&
        [statement.Resource].flat().some((resource) => arnLikeMatch(resource, request.resource)) &&
        Object.entries(statement.Condition ?? {}).every(([operator, keys]) =>
          Object.entries(keys).every(([key, raw]) => conditionHolds(operator, key, raw, request.context, spelling)),
        ),
    )
    .map((statement) => statement.Sid);
}

/**
 * The Sids of the Deny statements that refuse the request. Empty: the guard lets it pass.
 *
 * A request tag held in two spellings with two values: IAM was measured not to read the policy's spelling alone, so it
 * read the other spelling, or both. If it reads both, a statement refuses when it refuses under either. The two
 * readings give one answer when the policy's spelling refuses nothing that the other does not; then that is the answer.
 * Otherwise there is none: the request was not measured.
 */
function refusedBy(statements: readonly GuardStatement[], request: GuardRequest): string[] {
  const asThePolicySpells = refusedByReading(statements, request, "the policy's");
  const twice = heldInTwoSpellings(request.context);
  if (twice.length === 0) return asThePolicySpells;
  if (twice.some((key) => !key.startsWith("aws:requesttag/"))) {
    throw new Error(
      `The request holds ${twice.join(", ")} in two spellings with two values; which one IAM reads was measured for a request tag only.`,
    );
  }
  const asTheOther = refusedByReading(statements, request, "the other");
  const onlyAsThePolicySpells = asThePolicySpells.filter((sid) => !asTheOther.includes(sid));
  if (onlyAsThePolicySpells.length > 0) {
    throw new Error(
      `The request holds ${twice.join(", ")} in two spellings, and only the value under the policy's spelling is refused (${onlyAsThePolicySpells.join(", ")}); whether IAM reads it there was not measured.`,
    );
  }
  return asTheOther;
}

/**
 * The requests the guard is held to: one table, read here by the model above
 * and, on request, by the IAM policy simulator
 * (tests/bootstrap/test_tenant_tag_guard_simulation.py), so the model and IAM
 * answer the same questions. A case is one request as IAM authorizes it. A
 * create is two of them, both on the family taken literally: the create
 * action, and a tag request for its tags.
 */
type GuardCase = {
  readonly name: string;
  readonly action: string;
  /** Which of the table's resources the request is on. */
  readonly on: string;
  /** The tenant tag of whoever sends the request; null for a principal without one. */
  readonly principal: string | null;
  /**
   * The tenant tag the resource carries; null when it carries none. For the tag request of a create, the tenant the
   * request names: the service sends the request's tags as the resource's own.
   */
  readonly resource: string | null;
  /** The tags of a tag or create request. */
  readonly tags?: Readonly<Record<string, string>>;
  /** The tag keys of an untag request. */
  readonly keys?: readonly string[];
  /** The Sids that deny the request, in the order of the policy. */
  readonly refusedBy: readonly string[];
};
const GUARD_CASES = JSON.parse(
  fs.readFileSync(path.join(__dirname, "fixtures", "tenant-tag-guard-cases.json"), "utf8"),
) as { readonly tagKey: string; readonly resources: Readonly<Record<string, string>>; readonly cases: readonly GuardCase[] };

/** What IAM would hold for a case: the keys that are present, and no others. */
function requestOf(item: GuardCase): GuardRequest {
  const keys = item.keys ?? Object.keys(item.tags ?? {});
  return {
    action: item.action,
    resource: GUARD_CASES.resources[item.on],
    context: {
      ...(item.principal === null ? {} : { [`aws:PrincipalTag/${GUARD_CASES.tagKey}`]: item.principal }),
      ...(item.resource === null ? {} : { [`aws:ResourceTag/${GUARD_CASES.tagKey}`]: item.resource }),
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

/**
 * A create as Amazon Bedrock AgentCore was measured to authorize it (2026-11-30, a Runtime and a Gateway): the create
 * action on the family taken literally and, when the request carries tags, a tag request on the same string that
 * carries those tags as the resource's own. The live call is refused when one of the two is.
 */
function createOf(action: string, family: string, tags?: Readonly<Record<string, string>>, principal?: string): GuardRequest[] {
  const who: Record<string, string> = principal === undefined ? {} : { [PRINCIPAL_TAG]: principal };
  const keys = Object.keys(tags ?? {});
  const named: Record<string, readonly string[]> = keys.length > 0 ? { "aws:TagKeys": keys } : {};
  const tagsAs = (kind: string): Record<string, string> =>
    Object.fromEntries(Object.entries(tags ?? {}).map(([key, value]) => [`aws:${kind}/${key}`, value]));
  const create: GuardRequest = { action, resource: family, context: { ...who, ...named, ...tagsAs("RequestTag") } };
  if (keys.length === 0) return [create];
  return [create, { action: TAG, resource: family, context: { ...who, ...tagsAs("ResourceTag"), ...named, ...tagsAs("RequestTag") } }];
}

/** The Sids that refuse one of the requests a live call consists of, in the order of the policy. */
function refusedByAny(statements: readonly GuardStatement[], requests: readonly GuardRequest[]): string[] {
  const refused = new Set(requests.flatMap((request) => refusedBy(statements, request)));
  return statements.map((statement) => statement.Sid).filter((sid) => refused.has(sid));
}

describe("SCP-14 tenant-tag guard: who may change a tenant tag", () => {
  const guard = tenantTagGuardStatements() as unknown as GuardStatement[];
  const sids = guard.map((statement) => statement.Sid);
  const cases = GUARD_CASES.cases;
  const [STAYS, OWN_VALUE, TENANT_PRINCIPAL_ONLY, ONE_SPELLING, NO_CLAIM, CREATES_OWN] = TENANT_TAG_GUARD_RESOURCE_SIDS;
  const [NAMES_OWN, KEEPS_TAG] = TENANT_TAG_GUARD_PRINCIPAL_SIDS;
  const [CREATE_RUNTIME, CREATE_HARNESS, CREATE_GATEWAY] = TENANT_TAG_GUARD_CREATE_ACTIONS;
  const RUNTIME = GUARD_CASES.resources.runtime;
  const GATEWAY = GUARD_CASES.resources.gateway;
  const RUNTIME_FAMILY = GUARD_CASES.resources["runtime-family"];
  const GATEWAY_FAMILY = GUARD_CASES.resources["gateway-family"];
  /**
   * Where a create was measured to be authorized: on the family taken literally, by the name the case table gives it.
   * A harness's create was not measured, and is asked about on every resource only.
   */
  const FAMILY_OF: Readonly<Record<string, string>> = { [CREATE_RUNTIME]: "runtime-family", [CREATE_GATEWAY]: "gateway-family" };
  const MEASURED_CREATES: readonly (readonly [string, string])[] = [
    [CREATE_RUNTIME, RUNTIME_FAMILY],
    [CREATE_GATEWAY, GATEWAY_FAMILY],
  ];
  const onAFamily = (item: GuardCase): boolean => item.on.endsWith("-family");
  /** The guard without some of its statements: what a request would meet if they were not there. */
  const without = (...left: string[]): GuardStatement[] => guard.filter((statement) => !left.includes(statement.Sid));
  /** The guard as it stood while the first and the third statement named the whole family, the string taken literally included. */
  const onTheWholeFamily: GuardStatement[] = guard.map((statement) =>
    [STAYS, TENANT_PRINCIPAL_ONLY].includes(statement.Sid) ? { ...statement, Resource: [...TENANT_TAG_GUARD_RESOURCES] } : statement,
  );

  it.each(cases.map((item) => [item.name, item] as const))("%s", (_name, item) => {
    expect(GUARD_CASES.resources[item.on]).toBeDefined();
    expect(refusedBy(guard, requestOf(item))).toEqual(item.refusedBy);
  });

  it("holds a refusal for every statement and, beside every refusal, a request that passes", () => {
    expect(GUARD_CASES.tagKey).toBe("tenant-id");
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
    // A create is asked about in two places: on every resource, where the create statement stands, and on the family
    // taken literally, where a Runtime's and a Gateway's create were measured to be authorized. A harness's create was
    // not measured and is asked about on every resource only. Nothing but a create is asked about on every resource.
    expect(GUARD_CASES.resources.any).toBe("*");
    expect(RUNTIME_FAMILY).toMatch(/:runtime\/\*$/);
    expect(GATEWAY_FAMILY).toMatch(/:gateway\/\*$/);
    for (const item of cases) {
      const create = TENANT_TAG_GUARD_CREATE_ACTIONS.includes(item.action);
      if (item.on === "any") expect(`${item.name}: ${create}`).toBe(`${item.name}: true`);
      if (create) expect(["any", FAMILY_OF[item.action]]).toContain(item.on);
    }
    expect(cases.filter((item) => item.action === CREATE_HARNESS).map((item) => item.on)).toEqual(["any", "any", "any", "any"]);
    // Each half of a create is asked about on each family: the create action, which carries no resource tag, and the
    // tag request, which carries the tenant it asks for as the resource's own (null when it names no tenant).
    for (const [action, family] of Object.entries(FAMILY_OF)) {
      const halves = cases.filter((item) => item.on === family);
      expect(new Set(halves.map((item) => item.action))).toEqual(new Set([action, TAG]));
      for (const item of halves.filter((half) => half.action === action)) expect(item.resource).toBeNull();
      for (const item of halves.filter((half) => half.action === TAG)) {
        const asked = Object.entries(item.tags ?? {}).find(([key]) => key.toLowerCase() === GUARD_CASES.tagKey)?.[1] ?? null;
        expect(`${item.name}: ${item.resource}`).toBe(`${item.name}: ${asked}`);
      }
      // Both kinds of principal send each half.
      for (const half of [action, TAG]) {
        expect(new Set(halves.filter((item) => item.action === half).map((item) => item.principal === null))).toEqual(new Set([true, false]));
      }
    }
  });

  it("answers by kind of principal as the module says", () => {
    // The table of the module's header and of the operator guide, one row to a live call: a tag
    // request, or a create with the two requests it was measured to consist of. Each cell is the
    // answer for a tenant principal (it carries tenant-a) and for a principal without a tenant
    // tag that the SCP binds. `null`: that principal cannot send the request (it has no tenant
    // of its own to name).
    const A = "tenant-a";
    const B = "tenant-b";
    // What a live call consists of: one request, or the two requests of a create.
    type Row = readonly [string, (principal?: string) => GuardRequest[], boolean | null, boolean | null];
    const on = (resource: string): Row[] => [
      ["set its own tenant again on one that names it", () => [setsTenant(TAG, resource, A, { principal: A, carries: A })], true, null],
      ["hand one that names its tenant to another tenant", () => [setsTenant(TAG, resource, B, { principal: A, carries: A })], false, null],
      ["set the tag of one that names another tenant", (principal) => [setsTenant(TAG, resource, principal ?? B, { principal, carries: B })], false, false],
      ["write the value that one of another tenant already has", (principal) => [setsTenant(TAG, resource, B, { principal, carries: B })], false, false],
      ["remove the tag of one that names its tenant", () => [removesTenant(resource, { principal: A, carries: A })], true, null],
      ["remove the tag of one that names another tenant", (principal) => [removesTenant(resource, { principal, carries: B })], false, false],
      ["give its own tenant to one that names none", () => [setsTenant(TAG, resource, A, { principal: A })], false, null],
      ["give another tenant to one that names none", (principal) => [setsTenant(TAG, resource, B, { principal })], false, true],
      [
        "set other tags, whatever it names",
        (principal) => [
          {
            action: TAG,
            resource,
            context: { ...(principal ? { [PRINCIPAL_TAG]: principal } : {}), [RESOURCE_TAG]: B, "aws:TagKeys": ["team"], "aws:RequestTag/team": "travel" },
          },
        ],
        true,
        true,
      ],
      [
        "name the tag under another spelling",
        (principal) => [
          {
            action: TAG,
            resource,
            context: { ...(principal ? { [PRINCIPAL_TAG]: principal } : {}), "aws:TagKeys": ["Tenant-Id"], "aws:RequestTag/Tenant-Id": principal ?? A },
          },
        ],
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
    ];
    // A harness's create was not measured. What is documented is the create action, which names no resource type.
    const harness: Row[] = [
      ["create with its own tenant", () => [setsTenant(CREATE_HARNESS, "*", A, { principal: A })], true, null],
      ["create with another tenant", (principal) => [setsTenant(CREATE_HARNESS, "*", B, { principal })], false, true],
      [
        "create without tags",
        (principal) => [{ action: CREATE_HARNESS, resource: "*", context: { ...(principal ? { [PRINCIPAL_TAG]: principal } : {}) } }],
        true,
        true,
      ],
    ];
    const rows = [
      ...MEASURED_CREATES.flatMap(([action, family]) => creates(action, family)),
      ...harness,
      ...on(RUNTIME),
      ...on(GATEWAY),
    ];
    expect(rows).toHaveLength(2 * 5 + 3 + 2 * 10);
    for (const [what, requests, tenantPrincipal, withoutTenant] of rows) {
      if (tenantPrincipal !== null) {
        expect(`${what}: ${refusedByAny(guard, requests(A)).length === 0}`).toBe(`${what}: ${tenantPrincipal}`);
      }
      if (withoutTenant !== null) {
        expect(`${what}: ${refusedByAny(guard, requests(undefined)).length === 0}`).toBe(`${what}: ${withoutTenant}`);
      }
    }
    // Where the two kinds differ: a principal without a tenant tag names any tenant on what is
    // new or names none. It is how tenants are assigned.
    expect(rows.filter(([, , tenantPrincipal, withoutTenant]) => tenantPrincipal === false && withoutTenant === true).map(([what]) => what)).toEqual([
      "create with another tenant",
      "create with another tenant",
      "create with another tenant",
      "give another tenant to one that names none",
      "give another tenant to one that names none",
    ]);
  });

  it("refuses a tenant principal that creates a Runtime, a harness or a Gateway for another tenant", () => {
    expect([...TENANT_TAG_GUARD_CREATE_ACTIONS]).toEqual([
      "bedrock-agentcore:CreateAgentRuntime",
      "bedrock-agentcore:CreateHarness",
      "bedrock-agentcore:CreateGateway",
    ]);
    for (const action of TENANT_TAG_GUARD_CREATE_ACTIONS) {
      const mislabelled = setsTenant(action, "*", "tenant-b", { principal: "tenant-a" });
      // The create statement is the one statement that names a create action. Without it nothing refuses the action
      // itself, on whatever resource the service authorizes it, and for a harness nothing else is known to see the tag
      // a resource is born with: the portal would give the new resource to the tenant it names.
      expect(refusedBy(without(CREATES_OWN), mislabelled)).toEqual([]);
      expect(refusedBy(guard, mislabelled)).toEqual([CREATES_OWN]);
      // The key of a request tag is read in any spelling, so the value is held under every spelling.
      const spelled: GuardRequest = {
        action,
        resource: "*",
        context: { [PRINCIPAL_TAG]: "tenant-a", "aws:TagKeys": ["Tenant-Id"], "aws:RequestTag/Tenant-Id": "tenant-b" },
      };
      expect(refusedBy(guard, spelled)).toEqual([CREATES_OWN]);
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
    // The statement stands on every resource, which covers the family, and names only the three actions.
    const creation = guard.find((statement) => statement.Sid === CREATES_OWN)!;
    expect(creation.Resource).toBe("*");
    expect(creation.Action).toEqual([...TENANT_TAG_GUARD_CREATE_ACTIONS]);
    // It survives the switch that drops the principal tag statements.
    expect(
      (tenantTagGuardStatements({ protectPrincipalTenantTag: false }) as unknown as GuardStatement[]).map((statement) => statement.Sid),
    ).toContain(CREATES_OWN);
  });

  it("lets a principal without a tenant tag create with the tag, which the first and the third statement refused on the whole family", () => {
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
      // The defect that was measured. While the first and the third statement named the whole family, each of them
      // refused that tag request: for IAM the tag "is there" on a resource that is only being created.
      expect(refusedByAny(onTheWholeFamily, live)).toEqual([STAYS, TENANT_PRINCIPAL_ONLY]);
      for (const sid of [STAYS, TENANT_PRINCIPAL_ONLY]) {
        const alone = onTheWholeFamily.filter((statement) => statement.Sid === sid);
        expect(refusedBy(alone, live[1])).toEqual([sid]);
        // Twin: the same statement lets the create action itself pass, and a create that names no tenant.
        expect(refusedBy(alone, live[0])).toEqual([]);
        expect(refusedByAny(alone, createOf(action, family, { team: "travel" }))).toEqual([]);
      }
      // What hid it: a tag request on the family that carries no resource tag, which is not what the service sends.
      expect(refusedBy(onTheWholeFamily, setsTenant(TAG, family, "tenant-a"))).toEqual([]);
    }
    // The cases of the table that hold it: refused by the two statements as they stood, let through now.
    const pipelineCreates = cases.filter(
      (item) => item.action === TAG && onAFamily(item) && item.principal === null && item.tags?.[GUARD_CASES.tagKey] !== undefined,
    );
    expect(pipelineCreates.map((item) => item.on).sort()).toEqual(["gateway-family", "runtime-family"]);
    for (const item of pipelineCreates) {
      expect(item.resource).toBe(item.tags![GUARD_CASES.tagKey]);
      expect(item.refusedBy).toEqual([]);
      expect(refusedBy(onTheWholeFamily, requestOf(item))).toEqual([STAYS, TENANT_PRINCIPAL_ONLY]);
    }
    // The statements as they stood one step earlier still: the first without its condition on a tag that is there, the
    // second binding every principal, the third without its condition on the resource. They refused the same request.
    const earlier = guard
      .filter((statement) => [STAYS, OWN_VALUE, TENANT_PRINCIPAL_ONLY].includes(statement.Sid))
      .map((statement) => {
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

  it("changes no answer on a Runtime or Gateway that exists by leaving out the family taken literally", () => {
    // The first and the third statement name ids of two characters or more, which every id is. Every case of the table
    // that is not on a family is answered by the statements as they stood, on the whole family, as it is answered now.
    const elsewhere = cases.filter((item) => !onAFamily(item));
    expect(elsewhere.length).toBeGreaterThanOrEqual(99);
    for (const item of elsewhere) expect(refusedBy(onTheWholeFamily, requestOf(item))).toEqual(item.refusedBy);
    // On a family the two forms differ in four cases: the tag request of a create whose tenant is not the principal's
    // own. A tenant principal is still refused there, by the value statement. Only a principal without a tenant tag,
    // which assigns tenants, passes where it was refused.
    const differs = cases.filter((item) => onAFamily(item) && refusedBy(onTheWholeFamily, requestOf(item)).join() !== item.refusedBy.join());
    expect(differs.map((item) => item.name)).toEqual([
      "a create's tags on the Runtime family: a tenant principal with another tenant",
      "a create's tags on the Runtime family: a principal without a tenant",
      "a create's tags on the Gateway family: a tenant principal with another tenant",
      "a create's tags on the Gateway family: a principal without a tenant",
    ]);
    for (const item of differs) {
      expect(item.refusedBy).toEqual(item.principal === null ? [] : [OWN_VALUE]);
      expect(refusedBy(onTheWholeFamily, requestOf(item))).toEqual(item.principal === null ? [STAYS, TENANT_PRINCIPAL_ONLY] : [STAYS, OWN_VALUE]);
    }
    // A tag request on a Runtime or Gateway that exists names that resource's own ARN (measured: every refusal named
    // it), so another tenant and a principal without a tenant are refused there as before.
    for (const resource of [RUNTIME, GATEWAY, GUARD_CASES.resources["runtime-elsewhere"]]) {
      expect(refusedBy(guard, setsTenant(TAG, resource, "tenant-b", { principal: "tenant-b", carries: "tenant-a" }))).toEqual([STAYS]);
      expect(refusedBy(guard, removesTenant(resource, { principal: "tenant-b", carries: "tenant-a" }))).toEqual([STAYS]);
      expect(refusedBy(guard, setsTenant(TAG, resource, "tenant-a", { carries: "tenant-a" }))).toEqual([STAYS, TENANT_PRINCIPAL_ONLY]);
      expect(refusedBy(guard, removesTenant(resource, { carries: "tenant-a" }))).toEqual([STAYS, TENANT_PRINCIPAL_ONLY]);
    }
    // What the change rests on, said as a request. Were a tag request on a resource that exists ever authorized against
    // the family (the resource's tag is another tenant's, which no create sends), the two statements would not see it:
    // another tenant could write its own tenant, and anyone could remove the tag. The service authorizes such a request
    // against the resource's own ARN; a live check of the guard has to keep showing that.
    for (const family of [RUNTIME_FAMILY, GATEWAY_FAMILY]) {
      const taken = setsTenant(TAG, family, "tenant-b", { principal: "tenant-b", carries: "tenant-a" });
      const stripped = removesTenant(family, { principal: "tenant-b", carries: "tenant-a" });
      expect(refusedBy(guard, taken)).toEqual([]);
      expect(refusedBy(guard, stripped)).toEqual([]);
      expect(refusedBy(onTheWholeFamily, taken)).toEqual([STAYS]);
      expect(refusedBy(onTheWholeFamily, stripped)).toEqual([STAYS]);
      // The value is held there all the same: no tenant principal writes another tenant's value on a family.
      expect(refusedBy(guard, setsTenant(TAG, family, "tenant-a", { principal: "tenant-b", carries: "tenant-a" }))).toEqual([OWN_VALUE]);
    }
  });

  it("serves a tenant principal that creates for its own tenant, and holds the value and the spelling of what anyone creates with", () => {
    for (const [action, family] of MEASURED_CREATES) {
      // Its own tenant: neither half of the create is refused. The tag request carries the tenant it asks for, which
      // is the principal's own, so even on the whole family the first statement let it pass (measured in that form).
      const own = createOf(action, family, { "tenant-id": "tenant-a" }, "tenant-a");
      expect(refusedByAny(guard, own)).toEqual([]);
      expect(refusedByAny(onTheWholeFamily, own)).toEqual([]);
      // Another tenant: the value statement refuses the tag request and the create statement the create.
      expect(refusedByAny(guard, createOf(action, family, { "tenant-id": "tenant-b" }, "tenant-a"))).toEqual([OWN_VALUE, CREATES_OWN]);
      // The tag only under another spelling: refused for everybody, through the tag request. The create action is not
      // what refuses it, and without the spelling statement on the family such a create would pass.
      for (const principal of ["tenant-a", undefined]) {
        const spelled = createOf(action, family, { "Tenant-Id": "tenant-a" }, principal);
        expect(spelled.map((request) => refusedBy(guard, request))).toEqual([[], [ONE_SPELLING]]);
        expect(refusedByAny(without(ONE_SPELLING), spelled)).toEqual([]);
      }
      expect(refusedByAny(guard, createOf(action, family, { "Tenant-Id": "tenant-b" }, "tenant-a"))).toEqual([OWN_VALUE, ONE_SPELLING, CREATES_OWN]);
      // Twins: other tags, and no tags at all.
      for (const principal of ["tenant-a", undefined]) {
        expect(refusedByAny(guard, createOf(action, family, { team: "travel" }, principal))).toEqual([]);
        expect(refusedByAny(guard, createOf(action, family, undefined, principal))).toEqual([]);
      }
    }
    // A harness's create was not measured: on every resource the create statement lets its own tenant pass.
    expect(refusedBy(guard, setsTenant(CREATE_HARNESS, "*", "tenant-a", { principal: "tenant-a" }))).toEqual([]);
    // The same tag request on the ARN of a Runtime or Gateway that carries no tag is not a create. It is a claim of a
    // resource that exists, and is refused as one.
    expect(refusedBy(guard, setsTenant(TAG, RUNTIME, "tenant-a", { principal: "tenant-a" }))).toEqual([NO_CLAIM]);
    expect(refusedBy(guard, setsTenant(TAG, GATEWAY, "tenant-a", { principal: "tenant-a" }))).toEqual([NO_CLAIM]);
    // What the three statements that ask whether a tag is there name: every id of two characters or more, which is
    // every id. By the patterns of the API reference the shortest id has twelve.
    expect([...TENANT_TAG_GUARD_CLAIMABLE_RESOURCES]).toEqual([
      "arn:aws:bedrock-agentcore:*:*:runtime/??*",
      "arn:aws:bedrock-agentcore:*:*:gateway/??*",
    ]);
    for (const statement of guard.filter((candidate) => [STAYS, TENANT_PRINCIPAL_ONLY, NO_CLAIM].includes(candidate.Sid))) {
      expect(statement.Resource).toEqual([...TENANT_TAG_GUARD_CLAIMABLE_RESOURCES]);
    }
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
      "*",
    ]) {
      expect(claimable(arn)).toBe(false);
    }
    // The value statement and the spelling statement name the whole family, the string taken literally included: they
    // are what holds the tags of a create.
    for (const statement of guard.filter((candidate) => [OWN_VALUE, ONE_SPELLING].includes(candidate.Sid))) {
      expect(statement.Resource).toEqual([...TENANT_TAG_GUARD_RESOURCES]);
      for (const family of [RUNTIME_FAMILY, GATEWAY_FAMILY]) {
        expect([statement.Resource].flat().some((pattern) => arnLikeMatch(pattern, family))).toBe(true);
      }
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
    expect(onRuntime.length).toBeGreaterThanOrEqual(30);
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
    // No other AgentCore resource is named: a Memory's or a harness's tag is not held.
    expect(refusedBy(guard, { ...taken, resource: GUARD_CASES.resources.memory })).toEqual([]);
    expect(refusedBy(guard, { ...taken, resource: GUARD_CASES.resources.harness })).toEqual([]);
  });

  it("refuses a principal without a tenant, on a tag that is there, through a statement that holds no policy variable", () => {
    const third = guard.filter((statement) => statement.Sid === TENANT_PRINCIPAL_ONLY);
    const first = guard.filter((statement) => statement.Sid === STAYS);
    const untagged = cases.filter((item) => item.refusedBy.includes(TENANT_PRINCIPAL_ONLY));
    expect(untagged.length).toBeGreaterThanOrEqual(3);
    for (const item of untagged) {
      expect(item.principal).toBeNull();
      expect(item.resource).not.toBeNull();
      // The refusal does not rest on how IAM treats a variable that has no value.
      expect(refusedBy(third, requestOf(item))).toEqual([TENANT_PRINCIPAL_ONLY]);
      expect(JSON.stringify(third)).not.toContain("${");
      // By the documented rule the first statement refuses the same request as well.
      expect(refusedBy(first, requestOf(item))).toEqual([STAYS]);
    }
    // Twins: it binds no principal that carries a tenant, and no request on a resource that names none.
    for (const item of cases.filter((candidate) => candidate.principal !== null || candidate.resource === null)) {
      expect(refusedBy(third, requestOf(item))).toEqual([]);
    }
    // Nor the tag request of a create, which names the family taken literally and carries the tag it asks for: there
    // the two statements would refuse the principal that assigns tenants.
    const created = cases.filter((item) => item.action === TAG && onAFamily(item) && item.principal === null && item.resource !== null);
    expect(created.map((item) => item.on).sort()).toEqual(["gateway-family", "gateway-family", "runtime-family", "runtime-family"]);
    for (const item of created) {
      expect(refusedBy(third, requestOf(item))).toEqual([]);
      expect(refusedBy(first, requestOf(item))).toEqual([]);
    }
  });

  it("lets no request bring the tag onto a Runtime or Gateway under another spelling, or take it from a role that way", () => {
    // IAM reads a tag condition key in any spelling. AgentCore keeps `Tenant-Id` beside `tenant-id` as a tag of its
    // own (measured: a Runtime sent both then carried both), so a tag written under another spelling is a second
    // tenant tag for every statement that reads the resource's tag. The statements that compare the request's keys
    // exactly do not see such a request as one about the tag, and the value statement finds the principal's own value.
    const planted = cases.find((item) => item.name === "another tenant adds the tag under another spelling with its own tenant")!;
    expect(planted.tags).toEqual({ "Tenant-Id": "tenant-b" });
    expect(refusedBy(without(ONE_SPELLING), requestOf(planted))).toEqual([]);
    expect(refusedBy(guard, requestOf(planted))).toEqual([ONE_SPELLING]);
    // What the planted tag would be worth. The Runtime would carry tenant-a under `tenant-id` and tenant-b under
    // `Tenant-Id`, and the other tenant would then ask to write the tag as spelled. Which of the two a statement reads
    // as the resource's tenant is neither documented nor measured, so there is no answer for that request.
    const afterwards = (carried: Readonly<Record<string, string>>): GuardRequest => ({
      action: TAG,
      resource: RUNTIME,
      context: { [PRINCIPAL_TAG]: "tenant-b", ...carried, "aws:TagKeys": ["tenant-id"], [REQUEST_TAG]: "tenant-b" },
    });
    expect(() => refusedBy(guard, afterwards({ [RESOURCE_TAG]: "tenant-a", "aws:ResourceTag/Tenant-Id": "tenant-b" }))).toThrow(
      /in two spellings with two values; which one IAM reads was measured for a request tag only/,
    );
    // Read as the tenant's own tag, the request is refused. Read as the planted one, the first statement finds the
    // other tenant's own tenant and lets it write the tag as spelled: the Runtime would be taken over.
    expect(refusedBy(guard, afterwards({ [RESOURCE_TAG]: "tenant-a" }))).toEqual([STAYS]);
    expect(refusedBy(guard, afterwards({ "aws:ResourceTag/Tenant-Id": "tenant-b" }))).toEqual([]);
    // Every tag request of the table that names the tag only under another spelling is refused, on a Runtime, on a
    // Gateway and in the tags of a create (on a family), whoever sends it.
    const anotherSpelling = (item: GuardCase): boolean => {
      const keys = item.keys ?? Object.keys(item.tags ?? {});
      return keys.some((key) => key.toLowerCase() === "tenant-id") && !keys.includes("tenant-id");
    };
    const spelled = cases.filter((item) => [TAG, UNTAG].includes(item.action) && !["harness", "memory"].includes(item.on) && anotherSpelling(item));
    expect(new Set(spelled.map((item) => item.principal))).toEqual(new Set([null, "tenant-a", "tenant-b"]));
    expect(new Set(spelled.map((item) => item.on))).toEqual(new Set(["runtime", "gateway", "runtime-family", "gateway-family"]));
    expect(spelled.length).toBeGreaterThanOrEqual(13);
    for (const item of spelled) expect(item.refusedBy).toContain(ONE_SPELLING);
    // In the tags of a create it is refused for a tenant principal and for a principal without a tenant alike.
    for (const family of ["runtime-family", "gateway-family"]) {
      expect(new Set(spelled.filter((item) => item.on === family).map((item) => item.principal === null))).toEqual(new Set([true, false]));
    }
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

  it("answers a request that holds the tag in two spellings as far as it was measured, and no further", () => {
    // A tag request by the Runtime's own tenant that names the tag as spelled and as `Tenant-Id`.
    const twice = (asSpelled: string, other: string, principal = "tenant-a"): GuardRequest => ({
      action: TAG,
      resource: RUNTIME,
      context: {
        [PRINCIPAL_TAG]: principal,
        [RESOURCE_TAG]: "tenant-a",
        "aws:TagKeys": ["tenant-id", "Tenant-Id"],
        [REQUEST_TAG]: asSpelled,
        "aws:RequestTag/Tenant-Id": other,
      },
    });
    // Measured: with its own tenant in both spellings the request passes. (The Runtime then carries two tags.)
    expect(refusedBy(guard, twice("tenant-a", "tenant-a"))).toEqual([]);
    // Measured: with its own tenant as spelled and another tenant under the other spelling it is refused. Read under
    // the policy's spelling alone, no statement would refuse it; so IAM read the other spelling, or both, and either
    // way the value statement refuses.
    const mixed = twice("tenant-a", "tenant-b");
    expect(refusedByReading(guard, mixed, "the policy's")).toEqual([]);
    expect(refusedByReading(guard, mixed, "the other")).toEqual([OWN_VALUE]);
    expect(refusedBy(guard, mixed)).toEqual([OWN_VALUE]);
    // The two cases of the table are these two requests.
    const measured = cases.filter((item) => new Set(Object.keys(item.tags ?? {}).map((key) => key.toLowerCase())).size < Object.keys(item.tags ?? {}).length);
    expect(measured.map((item) => [item.on, item.principal, item.resource, item.tags, item.refusedBy])).toEqual([
      ["runtime", "tenant-a", "tenant-a", { "tenant-id": "tenant-a", "Tenant-Id": "tenant-b" }, [OWN_VALUE]],
      ["runtime", "tenant-a", "tenant-a", { "tenant-id": "tenant-a", "Tenant-Id": "tenant-a" }, []],
    ]);
    expect(requestOf(measured[0])).toEqual(mixed);
    // Not measured: another tenant's value as spelled, beside its own under the other spelling. If IAM reads the other
    // spelling the request passes and the Runtime is handed to the other tenant; if it reads both it is refused. The
    // model has no answer, and no case of the table rests on one.
    expect(() => refusedBy(guard, twice("tenant-b", "tenant-a"))).toThrow(
      /in two spellings, and only the value under the policy's spelling is refused \(TheTenantTagIsSetToItsOwnTenant\); whether IAM reads it there was not measured/,
    );
    // Not measured either: the same in a create. Both halves of it have no answer.
    for (const [action, family] of MEASURED_CREATES) {
      const created = createOf(action, family, { "tenant-id": "tenant-b", "Tenant-Id": "tenant-a" }, "tenant-a");
      expect(created).toHaveLength(2);
      expect(() => refusedBy(guard, created[0])).toThrow(/whether IAM reads it there was not measured/);
      expect(() => refusedBy(guard, created[1])).toThrow(/in two spellings/);
    }
    // Another tenant is refused by the first statement before any of this matters: it reads the resource's tag.
    const byAnotherTenant = twice("tenant-b", "tenant-a", "tenant-b");
    expect(refusedByReading(guard, byAnotherTenant, "the policy's")).toContain(STAYS);
    expect(refusedByReading(guard, byAnotherTenant, "the other")).toContain(STAYS);
    // Three spellings, or two of which neither is the policy's, were not measured.
    const thrice = { ...mixed, context: { ...mixed.context, "aws:RequestTag/TENANT-ID": "tenant-c" } };
    expect(() => refusedBy(guard, thrice)).toThrow(/in 3 spellings, of which 1 is the policy's/);
    const neither: GuardRequest = {
      action: TAG,
      resource: RUNTIME,
      context: { [PRINCIPAL_TAG]: "tenant-a", [RESOURCE_TAG]: "tenant-a", "aws:TagKeys": ["Tenant-Id", "TENANT-ID"], "aws:RequestTag/Tenant-Id": "tenant-a", "aws:RequestTag/TENANT-ID": "tenant-b" },
    };
    expect(() => refusedBy(guard, neither)).toThrow(/in 2 spellings, of which 0 is the policy's/);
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
    expect(byTenant.map((item) => item.on).sort()).toEqual(["gateway", "runtime", "runtime"]);
    expect(byAssigner.map((item) => item.on).sort()).toEqual(["gateway", "runtime", "runtime"]);
    for (const item of byTenant) expect(item.refusedBy).toContain(NO_CLAIM);
    for (const item of byAssigner) expect(item.refusedBy).toEqual([]);
    // Without the claim statement a tenant principal would take what names no tenant as its own.
    for (const item of byTenant.filter((candidate) => candidate.tags![GUARD_CASES.tagKey] === candidate.principal)) {
      expect(refusedBy(without(NO_CLAIM), requestOf(item))).toEqual([]);
    }
    // The statement binds a tag request, on a resource without the tag, by a principal with one.
    const claim = guard.find((statement) => statement.Sid === NO_CLAIM)!;
    expect(claim.Action).toBe(TAG);
    expect(claim.Condition).toEqual({
      "ForAnyValue:StringEquals": { "aws:TagKeys": ["tenant-id"] },
      Null: { [PRINCIPAL_TAG]: "false", [RESOURCE_TAG]: "true" },
    });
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
  });

  it("is not satisfied by a guide that shows some of the statements, another order or a changed one", () => {
    const code = tenantTagGuardStatements() as readonly Record<string, unknown>[];
    const copy = (): Record<string, unknown>[] => JSON.parse(JSON.stringify(code)) as Record<string, unknown>[];
    expect(guideDifferences(copy(), code)).toEqual([]);
    // The first two statements alone: what the guide showed, and what the comparison once accepted.
    expect(guideDifferences(copy().slice(0, 2), code)).toEqual(
      code.slice(2).map((statement) => `the guide does not show ${String(statement.Sid)}`),
    );
    // The six resource tag statements without the three about a principal's own tag.
    expect(guideDifferences(copy().slice(0, 6), code)).toHaveLength(3);
    expect(guideDifferences([], code)).toHaveLength(code.length);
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
  });

  it("is one policy an account can hold next to the others, under the size limit", () => {
    const scp14 = scp14TenantTagGuard();
    expect(scp14.bodyJson.length).toBeLessThanOrEqual(SCP_BODY_SOFT_LIMIT);
    expect(scp14.bodyJson.length).toBeLessThan(SCP_BODY_HARD_LIMIT);
    expect((scp14.body as { Statement: unknown[] }).Statement).toHaveLength(9);
    for (const statement of (scp14.body as { Statement: GuardStatement[] }).Statement) {
      expect(statement.Effect).toBe("Deny");
    }
    // The guide states the number of statements and the size of the policy they make, as they are.
    const size = scp14.bodyJson.length.toLocaleString("en-US");
    expect(fs.readFileSync(GUIDE, "utf8")).toContain(
      `These are its statements, all nine (${size} characters as one policy; a service control policy holds ${SCP_BODY_HARD_LIMIT.toLocaleString("en-US")}):`,
    );
  });

  it("the model reads a statement the way the guard relies on", () => {
    // The four operators, each with the request that must hold and the one that must not.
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
    // The name of a context key is read in any spelling; its value is not.
    expect(conditionHolds("StringEquals", "aws:RequestTag/tenant-id", "tenant-a", spelled)).toBe(true);
    expect(conditionHolds("StringEquals", "aws:RequestTag/tenant-id", "Tenant-A", spelled)).toBe(false);
    expect(conditionHolds("Null", "aws:RequestTag/tenant-id", "false", spelled)).toBe(true);
    expect(() => conditionHolds("ForAllValues:StringEquals", "aws:TagKeys", ["tenant-id"], context)).toThrow(/Unexpected operator/);
    // A key held in two spellings: one value in both is that value; two values are read as the spelling that is asked for.
    const twice = { "aws:RequestTag/tenant-id": "tenant-a", "aws:RequestTag/Tenant-Id": "tenant-b" };
    expect(contextValue({ "aws:RequestTag/tenant-id": "tenant-a", "aws:RequestTag/Tenant-Id": "tenant-a" }, "aws:RequestTag/tenant-id")).toBe("tenant-a");
    expect(contextValue(twice, "aws:RequestTag/tenant-id")).toBe("tenant-a");
    expect(contextValue(twice, "aws:RequestTag/tenant-id", "the other")).toBe("tenant-b");
    expect(conditionHolds("StringNotEquals", "aws:RequestTag/tenant-id", "tenant-a", twice)).toBe(false);
    expect(conditionHolds("StringNotEquals", "aws:RequestTag/tenant-id", "tenant-a", twice, "the other")).toBe(true);
    expect(heldInTwoSpellings({ ...twice, "aws:TagKeys": ["tenant-id", "Tenant-Id"] })).toEqual(["aws:requesttag/tenant-id"]);
    expect(heldInTwoSpellings({ "aws:RequestTag/tenant-id": "tenant-a", "aws:RequestTag/Tenant-Id": "tenant-a" })).toEqual([]);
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
  });
});
