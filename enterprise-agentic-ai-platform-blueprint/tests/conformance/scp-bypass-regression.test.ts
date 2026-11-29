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
 * move a Runtime, or itself, to another tenant, each beside the request that
 * must still pass, and the statements of the operator guide kept equal to
 * the code.
 *
 * Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
 * SPDX-License-Identifier: MIT-0
 */
import * as fs from "node:fs";
import * as path from "node:path";

import {
  buildScpSet,
  scp14TenantTagGuard,
  SCP_BODY_SOFT_LIMIT,
  TENANT_TAG_GUARD_PRINCIPAL_SIDS,
  TENANT_TAG_GUARD_RUNTIME_SIDS,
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
 * The values of `aws:TagKeys` are compared as they are written. A request
 * that holds one key in two spellings has no defined answer, and the model
 * refuses it.
 * It says what the statements mean. It does not say which keys a service
 * puts into a request; that is measured live. The IAM policy simulator
 * answers the same requests the same way (tests/bootstrap, on request).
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

/** The value of a context key, whose name IAM reads in any spelling. Undefined when the request does not hold it. */
function contextValue(context: GuardRequest["context"], key: string): string | readonly string[] | undefined {
  const held = Object.entries(context).filter(([name]) => name.toLowerCase() === key.toLowerCase());
  if (held.length > 1) {
    throw new Error(`The request holds ${key} in two spellings; IAM reads one of them, and which is not defined.`);
  }
  return held[0]?.[1];
}

/** A policy value with its variables resolved, or undefined when one of them has no value. */
function resolvedValue(value: string, context: GuardRequest["context"]): string | undefined {
  let missing = false;
  const text = value.replace(/\$\{([^}]+)\}/g, (_match, key: string) => {
    const actual = contextValue(context, key);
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
): boolean {
  const actual = contextValue(context, key);
  const expected = [raw].flat().map((value) => resolvedValue(value, context));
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

/** The Sids of the Deny statements that refuse the request. Empty: the guard lets it pass. */
function refusedBy(statements: readonly GuardStatement[], request: GuardRequest): string[] {
  return statements
    .filter(
      (statement) =>
        statement.Effect === "Deny" &&
        [statement.Action].flat().some((action) => arnLikeMatch(action, request.action)) &&
        [statement.Resource].flat().some((resource) => arnLikeMatch(resource, request.resource)) &&
        Object.entries(statement.Condition ?? {}).every(([operator, keys]) =>
          Object.entries(keys).every(([key, raw]) => conditionHolds(operator, key, raw, request.context)),
        ),
    )
    .map((statement) => statement.Sid);
}

/**
 * The requests the guard is held to: one table, read here by the model above
 * and, on request, by the IAM policy simulator
 * (tests/bootstrap/test_tenant_tag_guard_simulation.py), so the model and IAM
 * answer the same questions.
 */
type GuardCase = {
  readonly name: string;
  readonly action: string;
  /** Which of the table's resources the request is on. */
  readonly on: string;
  /** The tenant tag of whoever sends the request; null for a principal without one. */
  readonly principal: string | null;
  /** The tenant tag the resource carries; null when it carries none. */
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

describe("SCP-14 tenant-tag guard: who may change a tenant tag", () => {
  const guard = tenantTagGuardStatements() as unknown as GuardStatement[];
  const sids = guard.map((statement) => statement.Sid);
  const cases = GUARD_CASES.cases;
  const [STAYS, OWN_VALUE, TENANT_PRINCIPAL_ONLY, ONE_SPELLING] = TENANT_TAG_GUARD_RUNTIME_SIDS;
  const [NAMES_OWN, KEEPS_TAG] = TENANT_TAG_GUARD_PRINCIPAL_SIDS;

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
  });

  it("refuses a principal without a tenant through statement 3 alone, which holds no policy variable", () => {
    const third = guard.filter((statement) => statement.Sid === TENANT_PRINCIPAL_ONLY);
    const firstTwo = guard.filter((statement) => [STAYS, OWN_VALUE].includes(statement.Sid));
    const untagged = cases.filter((item) => item.refusedBy.includes(TENANT_PRINCIPAL_ONLY));
    expect(untagged.length).toBeGreaterThanOrEqual(3);
    for (const item of untagged) {
      expect(item.principal).toBeNull();
      // The refusal does not rest on how IAM treats a variable that has no value.
      expect(refusedBy(third, requestOf(item))).toEqual([TENANT_PRINCIPAL_ONLY]);
      // By the documented rule the first two refuse the same request as well.
      expect(refusedBy(firstTwo, requestOf(item))).not.toEqual([]);
    }
    // Twin: statement 3 binds no principal that carries a tenant.
    for (const item of cases.filter((candidate) => candidate.principal !== null)) {
      expect(refusedBy(third, requestOf(item))).toEqual([]);
    }
  });

  it("lets no request bring the tag onto a Runtime under another spelling, or take it from a role that way", () => {
    // IAM reads `aws:ResourceTag/tenant-id` from a tag in any spelling, one of them when a
    // Runtime carries two. The statements of the guide compare the request's keys exactly,
    // so without the spelling statement another tenant could add `Tenant-Id` with its own
    // tenant: the first does not see a request about the tag, the second finds the
    // principal's own value.
    const planted = cases.find((item) => item.name === "another tenant adds the tag under another spelling with its own tenant")!;
    expect(planted.tags).toEqual({ "Tenant-Id": "tenant-b" });
    const asMeasured = guard.filter((statement) => statement.Sid !== ONE_SPELLING);
    expect(refusedBy(asMeasured, requestOf(planted))).toEqual([]);
    expect(refusedBy(guard, requestOf(planted))).toEqual([ONE_SPELLING]);
    // What the planted tag would be worth: with it on the Runtime, the first statement reads a
    // tenant tag that is the other tenant's own, and lets that tenant write the real one.
    const afterwards: GuardRequest = {
      action: "bedrock-agentcore:TagResource",
      resource: GUARD_CASES.resources.runtime,
      context: {
        "aws:PrincipalTag/tenant-id": "tenant-b",
        "aws:ResourceTag/Tenant-Id": "tenant-b",
        "aws:TagKeys": ["tenant-id"],
        "aws:RequestTag/tenant-id": "tenant-b",
      },
    };
    expect(refusedBy(guard, afterwards)).toEqual([]);
    // Every request of the matrix that names the tag only under another spelling is refused on
    // a Runtime, whoever sends it.
    const anotherSpelling = (item: GuardCase): boolean => {
      const keys = item.keys ?? Object.keys(item.tags ?? {});
      return keys.some((key) => key.toLowerCase() === "tenant-id") && !keys.includes("tenant-id");
    };
    const onRuntimes = cases.filter((item) => item.on === "runtime" && anotherSpelling(item));
    expect(onRuntimes.map((item) => item.principal).sort()).toEqual([null, null, "tenant-a", "tenant-b", "tenant-b", "tenant-b"]);
    for (const item of onRuntimes) expect(item.refusedBy).toContain(ONE_SPELLING);
    // A role's tag keys are not case sensitive: removing `TENANT-ID` removes the tenant tag.
    const stripped = cases.find((item) => item.name === "a tenant principal removes the tenant tag of a role under another spelling")!;
    expect(stripped.keys).toEqual(["TENANT-ID"]);
    expect(refusedBy(guard, requestOf(stripped))).toEqual([KEEPS_TAG]);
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
    expect(refusedBy(exact, requestOf(stripped))).toEqual([]);
  });

  it("has no answer for a request that holds the tag in two spellings", () => {
    const twice: GuardRequest = {
      action: "bedrock-agentcore:TagResource",
      resource: GUARD_CASES.resources.runtime,
      context: {
        "aws:PrincipalTag/tenant-id": "tenant-a",
        "aws:ResourceTag/tenant-id": "tenant-a",
        "aws:TagKeys": ["tenant-id", "Tenant-Id"],
        "aws:RequestTag/tenant-id": "tenant-a",
        "aws:RequestTag/Tenant-Id": "tenant-b",
      },
    };
    // IAM compares one of the two values with the principal's tenant. The guard keeps another
    // tenant from sending such a request (the first statement refuses it before that matters),
    // and cannot keep a Runtime's own tenant from it.
    expect(() => refusedBy(guard, twice)).toThrow(/in two spellings/);
    const byAnotherTenant = { ...twice, context: { ...twice.context, "aws:PrincipalTag/tenant-id": "tenant-b" } };
    expect(refusedBy(guard.filter((statement) => statement.Sid === STAYS), byAnotherTenant)).toEqual([STAYS]);
  });

  it("lets nobody give a tenant to a Runtime that has no tenant tag", () => {
    // The owner's decision: a Runtime without the tag is not claimed later, it is recreated.
    // The same reading applies to a create that carries the tag, if the service evaluates it as
    // a tag request on a Runtime that has no tag yet. That is the first thing to measure live.
    const claims = cases.filter(
      (item) => item.on === "runtime" && item.resource === null && item.tags?.[GUARD_CASES.tagKey] !== undefined,
    );
    expect(claims.map((item) => item.principal).sort()).toEqual([null, "tenant-a"]);
    for (const item of claims) expect(item.refusedBy).toContain(STAYS);
  });

  it("binds only a tenant principal with the principal tag statements, and leaves them out when switched off", () => {
    const runtimeOnly = tenantTagGuardStatements({ protectPrincipalTenantTag: false }) as unknown as GuardStatement[];
    for (const item of cases) {
      const runtimeSids = item.refusedBy.filter((sid) => TENANT_TAG_GUARD_RUNTIME_SIDS.includes(sid));
      expect(refusedBy(runtimeOnly, requestOf(item))).toEqual(runtimeSids);
      // Statements 4 to 6 never refuse a principal that carries no tenant: that is how tenants are assigned.
      if (item.principal === null) {
        expect(item.refusedBy.filter((sid) => TENANT_TAG_GUARD_PRINCIPAL_SIDS.includes(sid))).toEqual([]);
      }
    }
  });

  it("closes the detour through the principal's own tag, which the Runtime statements alone leave open", () => {
    const retagItself: GuardRequest = {
      action: "iam:TagRole",
      resource: GUARD_CASES.resources.role,
      context: { "aws:PrincipalTag/tenant-id": "tenant-b", "aws:TagKeys": ["tenant-id"], "aws:RequestTag/tenant-id": "tenant-a" },
    };
    const takeTheRuntime = (who: string): GuardRequest => ({
      action: "bedrock-agentcore:TagResource",
      resource: GUARD_CASES.resources.runtime,
      context: {
        "aws:PrincipalTag/tenant-id": who,
        "aws:ResourceTag/tenant-id": "tenant-a",
        "aws:TagKeys": ["tenant-id"],
        "aws:RequestTag/tenant-id": who,
      },
    });
    // Tenant B cannot take tenant A's Runtime as itself.
    expect(refusedBy(guard, takeTheRuntime("tenant-b"))).toEqual([STAYS]);
    // With only the three Runtime statements it could first name its own role tenant A, and a
    // principal of tenant A passes them.
    const runtimeOnly = tenantTagGuardStatements({ protectPrincipalTenantTag: false }) as unknown as GuardStatement[];
    expect(refusedBy(runtimeOnly, retagItself)).toEqual([]);
    expect(refusedBy(runtimeOnly, takeTheRuntime("tenant-a"))).toEqual([]);
    // The full guard stops the first step.
    expect(refusedBy(guard, retagItself)).toEqual([NAMES_OWN]);
  });
});

describe("SCP-14 tenant-tag guard: the policy and the operator guide", () => {
  const GUIDE = path.join(__dirname, "..", "..", "docs", "AGENT_FACTORY_PORTAL.md");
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

  it("shows the first two statements exactly as the policy holds them", () => {
    const code = new Map(tenantTagGuardStatements().map((statement) => [statement.Sid as string, statement]));
    const guide = guideStatements();
    const shown = guide.map((statement) => statement.Sid);
    // What an operator without an organization copies into a permissions boundary.
    expect(shown).toEqual(expect.arrayContaining(TENANT_TAG_GUARD_RUNTIME_SIDS.slice(0, 2)));
    for (const statement of guide) {
      const sid = statement.Sid as string;
      expect(code.has(sid)).toBe(true);
      // Byte for byte: the same keys in the same order with the same values.
      expect(JSON.stringify(statement)).toBe(JSON.stringify(code.get(sid)));
    }
  });

  it("is one policy an account can hold next to the others, under the size limit", () => {
    const scp14 = scp14TenantTagGuard();
    expect(scp14.bodyJson.length).toBeLessThanOrEqual(SCP_BODY_SOFT_LIMIT);
    expect((scp14.body as { Statement: unknown[] }).Statement).toHaveLength(7);
    for (const statement of (scp14.body as { Statement: GuardStatement[] }).Statement) {
      expect(statement.Effect).toBe("Deny");
    }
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
  });
});
