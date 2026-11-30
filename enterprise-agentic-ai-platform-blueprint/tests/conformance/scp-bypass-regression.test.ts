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
 * each kind of principal may do, whichever way the tags of a create are
 * evaluated; and the statements of the operator guide kept equal to the
 * code, every one of them.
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
 * The values of `aws:TagKeys` are compared as they are written. A request
 * that holds one key in two spellings has no defined answer, and the model
 * refuses it.
 * A statement applies when one of its resources covers the request's: `*` is
 * any run of characters and `?` exactly one. A create has no ARN to name and
 * is authorized against `*`, which only a statement on every resource
 * covers. A family taken literally (`.../runtime/*`) is a resource like any
 * other string.
 * It says what the statements mean. It does not say which keys a service
 * puts into a request, nor which resource it names for the tags of a create;
 * that is measured live. The IAM policy simulator answers the same requests
 * the same way (tests/bootstrap, on request).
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

describe("SCP-14 tenant-tag guard: who may change a tenant tag", () => {
  const guard = tenantTagGuardStatements() as unknown as GuardStatement[];
  const sids = guard.map((statement) => statement.Sid);
  const cases = GUARD_CASES.cases;
  const [STAYS, OWN_VALUE, TENANT_PRINCIPAL_ONLY, ONE_SPELLING, NO_CLAIM, CREATES_OWN] = TENANT_TAG_GUARD_RESOURCE_SIDS;
  const [NAMES_OWN, KEEPS_TAG] = TENANT_TAG_GUARD_PRINCIPAL_SIDS;
  const RUNTIME = GUARD_CASES.resources.runtime;
  const GATEWAY = GUARD_CASES.resources.gateway;
  /** The guard without some of its statements: what a request would meet if they were not there. */
  const without = (...left: string[]): GuardStatement[] => guard.filter((statement) => !left.includes(statement.Sid));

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
    // A create is asked about on every resource, as it is authorized, and on nothing else.
    for (const item of cases) {
      expect(item.on === "any").toBe(TENANT_TAG_GUARD_CREATE_ACTIONS.includes(item.action));
    }
    expect(GUARD_CASES.resources.any).toBe("*");
  });

  it("answers by kind of principal as the module says", () => {
    // The table of the module's header and of the operator guide, one row to a request. Each
    // cell is the answer for a tenant principal (it carries tenant-a) and for a principal
    // without a tenant tag that the SCP binds. `null`: that principal cannot send the request
    // (it has no tenant of its own to name).
    const A = "tenant-a";
    const B = "tenant-b";
    type Row = readonly [string, (principal?: string) => GuardRequest, boolean | null, boolean | null];
    const on = (resource: string): Row[] => [
      ["set its own tenant again on one that names it", () => setsTenant(TAG, resource, A, { principal: A, carries: A }), true, null],
      ["hand one that names its tenant to another tenant", () => setsTenant(TAG, resource, B, { principal: A, carries: A }), false, null],
      ["set the tag of one that names another tenant", (principal) => setsTenant(TAG, resource, principal ?? B, { principal, carries: B }), false, false],
      ["write the value that one of another tenant already has", (principal) => setsTenant(TAG, resource, B, { principal, carries: B }), false, false],
      ["remove the tag of one that names its tenant", () => removesTenant(resource, { principal: A, carries: A }), true, null],
      ["remove the tag of one that names another tenant", (principal) => removesTenant(resource, { principal, carries: B }), false, false],
      ["give its own tenant to one that names none", () => setsTenant(TAG, resource, A, { principal: A }), false, null],
      ["give another tenant to one that names none", (principal) => setsTenant(TAG, resource, B, { principal }), false, true],
      [
        "set other tags, whatever it names",
        (principal) => ({
          action: TAG,
          resource,
          context: { ...(principal ? { [PRINCIPAL_TAG]: principal } : {}), [RESOURCE_TAG]: B, "aws:TagKeys": ["team"], "aws:RequestTag/team": "travel" },
        }),
        true,
        true,
      ],
      [
        "name the tag under another spelling",
        (principal) => ({
          action: TAG,
          resource,
          context: { ...(principal ? { [PRINCIPAL_TAG]: principal } : {}), "aws:TagKeys": ["Tenant-Id"], "aws:RequestTag/Tenant-Id": principal ?? A },
        }),
        false,
        false,
      ],
    ];
    const creates = (action: string): Row[] => [
      ["create with its own tenant", () => setsTenant(action, "*", A, { principal: A }), true, null],
      ["create with another tenant", (principal) => setsTenant(action, "*", B, { principal }), false, true],
      [
        "create without the tenant tag",
        (principal) => ({ action, resource: "*", context: { ...(principal ? { [PRINCIPAL_TAG]: principal } : {}) } }),
        true,
        true,
      ],
    ];
    const rows = [
      ...TENANT_TAG_GUARD_CREATE_ACTIONS.flatMap(creates),
      ...on(RUNTIME),
      ...on(GATEWAY),
    ];
    expect(rows).toHaveLength(3 * 3 + 2 * 10);
    for (const [what, request, tenantPrincipal, withoutTenant] of rows) {
      if (tenantPrincipal !== null) {
        expect(`${what}: ${refusedBy(guard, request(A)).length === 0}`).toBe(`${what}: ${tenantPrincipal}`);
      }
      if (withoutTenant !== null) {
        expect(`${what}: ${refusedBy(guard, request(undefined)).length === 0}`).toBe(`${what}: ${withoutTenant}`);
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
      // A create is authorized against every resource: no statement on a Runtime's or a Gateway's
      // ARN matches it. Without the create statement the tag a resource is born with is held by
      // nothing, and the portal would give the new resource to the tenant it names.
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
    // The statement stands on every resource, and names only the three actions.
    const creation = guard.find((statement) => statement.Sid === CREATES_OWN)!;
    expect(creation.Resource).toBe("*");
    expect(creation.Action).toEqual([...TENANT_TAG_GUARD_CREATE_ACTIONS]);
    // It survives the switch that drops the principal tag statements.
    expect(
      (tenantTagGuardStatements({ protectPrincipalTenantTag: false }) as unknown as GuardStatement[]).map((statement) => statement.Sid),
    ).toContain(CREATES_OWN);
  });

  it("serves a principal without a tenant tag that creates with the tag, however AgentCore evaluates the tags of a create", () => {
    // A deployment pipeline that serves several tenants carries no tenant tag. What AgentCore
    // authorizes the tags of a create against is not documented, so the three possibilities are
    // all asked: the create action on `*` alone; also a tag request on the family taken
    // literally; also a tag request on the new resource's own ARN, which carries no tag yet.
    const requests = (principal?: string): GuardRequest[] => [
      ...TENANT_TAG_GUARD_CREATE_ACTIONS.map((action) => setsTenant(action, "*", "tenant-a", { principal })),
      setsTenant(TAG, GUARD_CASES.resources["runtime-family"], "tenant-a", { principal }),
      setsTenant(TAG, GUARD_CASES.resources["gateway-family"], "tenant-a", { principal }),
      setsTenant(TAG, RUNTIME, "tenant-a", { principal }),
      setsTenant(TAG, GATEWAY, "tenant-a", { principal }),
    ];
    for (const request of requests()) expect(refusedBy(guard, request)).toEqual([]);
    // The statements as they stood before: the first without its condition on a tag that is
    // there, the second binding every principal, the third without its condition on the
    // resource. They refused the tag request of every create, also a pipeline's.
    const asItWas = guard
      .filter((statement) => [STAYS, OWN_VALUE, TENANT_PRINCIPAL_ONLY].includes(statement.Sid))
      .map((statement) => {
        const condition = JSON.parse(JSON.stringify(statement.Condition)) as Record<string, Record<string, string | string[]>>;
        if (statement.Sid === STAYS) delete condition.Null;
        if (statement.Sid === OWN_VALUE) delete condition.Null[PRINCIPAL_TAG];
        if (statement.Sid === TENANT_PRINCIPAL_ONLY) delete condition.Null[RESOURCE_TAG];
        return { ...statement, Condition: condition };
      });
    for (const request of requests().slice(TENANT_TAG_GUARD_CREATE_ACTIONS.length)) {
      expect(refusedBy(asItWas, request)).toEqual([STAYS, OWN_VALUE, TENANT_PRINCIPAL_ONLY]);
    }
    // Twin: what such a principal still cannot do is change or remove a tag that is there.
    expect(refusedBy(guard, setsTenant(TAG, RUNTIME, "tenant-b", { carries: "tenant-a" }))).toEqual([STAYS, TENANT_PRINCIPAL_ONLY]);
    expect(refusedBy(guard, removesTenant(GATEWAY, { carries: "tenant-a" }))).toEqual([STAYS, TENANT_PRINCIPAL_ONLY]);
  });

  it("serves a tenant principal that creates for its own tenant, unless the tags of a create are evaluated on the new resource's own ARN", () => {
    const own = (action: string, resource: string): GuardRequest => setsTenant(action, resource, "tenant-a", { principal: "tenant-a" });
    for (const action of TENANT_TAG_GUARD_CREATE_ACTIONS) expect(refusedBy(guard, own(action, "*"))).toEqual([]);
    // The family taken literally is not a resource that exists, so it is not a claim.
    expect(refusedBy(guard, own(TAG, GUARD_CASES.resources["runtime-family"]))).toEqual([]);
    expect(refusedBy(guard, own(TAG, GUARD_CASES.resources["gateway-family"]))).toEqual([]);
    // The value and the spelling are held there as on a resource that exists.
    expect(
      refusedBy(guard, setsTenant(TAG, GUARD_CASES.resources["runtime-family"], "tenant-b", { principal: "tenant-a" })),
    ).toEqual([OWN_VALUE]);
    // On the ARN of a resource that carries no tag it is the request of a claim, and is refused
    // as one. This is the case the first live measurement decides.
    expect(refusedBy(guard, own(TAG, RUNTIME))).toEqual([NO_CLAIM]);
    expect(refusedBy(guard, own(TAG, GATEWAY))).toEqual([NO_CLAIM]);
    // What the claim statement names: every id of two characters or more, which is every id.
    expect([...TENANT_TAG_GUARD_CLAIMABLE_RESOURCES]).toEqual([
      "arn:aws:bedrock-agentcore:*:*:runtime/??*",
      "arn:aws:bedrock-agentcore:*:*:gateway/??*",
    ]);
    const claim = guard.find((statement) => statement.Sid === NO_CLAIM)!;
    expect(claim.Resource).toEqual([...TENANT_TAG_GUARD_CLAIMABLE_RESOURCES]);
    const claimable = (arn: string): boolean => TENANT_TAG_GUARD_CLAIMABLE_RESOURCES.some((pattern) => arnLikeMatch(pattern, arn));
    for (const id of ["travel_agent-0123456789", "a-0123456789", "ab", "x1", "travel_agent-0123456789/runtime-endpoint/DEFAULT"]) {
      expect(claimable(`arn:aws:bedrock-agentcore:eu-west-1:444444444444:runtime/${id}`)).toBe(true);
      expect(claimable(`arn:aws:bedrock-agentcore:us-west-2:555555555555:gateway/${id}`)).toBe(true);
    }
    for (const arn of [
      GUARD_CASES.resources["runtime-family"],
      GUARD_CASES.resources["gateway-family"],
      "arn:aws:bedrock-agentcore:eu-west-1:444444444444:runtime/",
      "arn:aws:bedrock-agentcore:eu-west-1:444444444444:runtime/x",
      GUARD_CASES.resources.memory,
      GUARD_CASES.resources.harness,
      "*",
    ]) {
      expect(claimable(arn)).toBe(false);
    }
    // Every other resource statement names the whole family, the literal string included.
    for (const statement of guard.filter((candidate) => [STAYS, OWN_VALUE, TENANT_PRINCIPAL_ONLY, ONE_SPELLING].includes(candidate.Sid))) {
      expect(statement.Resource).toEqual([...TENANT_TAG_GUARD_RESOURCES]);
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
  });

  it("lets no request bring the tag onto a Runtime or Gateway under another spelling, or take it from a role that way", () => {
    // AgentCore tag keys are not case sensitive, and a tag with an existing key overwrites its
    // value: `Tenant-Id` written by another tenant would replace the tenant tag. The statements
    // that compare the request's keys exactly do not see such a request as one about the tag,
    // and the value statement finds the principal's own value.
    const planted = cases.find((item) => item.name === "another tenant adds the tag under another spelling with its own tenant")!;
    expect(planted.tags).toEqual({ "Tenant-Id": "tenant-b" });
    expect(refusedBy(without(ONE_SPELLING), requestOf(planted))).toEqual([]);
    expect(refusedBy(guard, requestOf(planted))).toEqual([ONE_SPELLING]);
    // What the planted tag would be worth: with it on the Runtime, the first statement reads a
    // tenant tag that is the other tenant's own, and lets that tenant write the tag as spelled.
    const afterwards: GuardRequest = {
      action: TAG,
      resource: RUNTIME,
      context: {
        [PRINCIPAL_TAG]: "tenant-b",
        "aws:ResourceTag/Tenant-Id": "tenant-b",
        "aws:TagKeys": ["tenant-id"],
        [REQUEST_TAG]: "tenant-b",
      },
    };
    expect(refusedBy(guard, afterwards)).toEqual([]);
    // Every tag request of the table that names the tag only under another spelling is refused,
    // on a Runtime, on a Gateway and on a family, whoever sends it.
    const anotherSpelling = (item: GuardCase): boolean => {
      const keys = item.keys ?? Object.keys(item.tags ?? {});
      return keys.some((key) => key.toLowerCase() === "tenant-id") && !keys.includes("tenant-id");
    };
    const spelled = cases.filter((item) => [TAG, UNTAG].includes(item.action) && !["harness", "memory"].includes(item.on) && anotherSpelling(item));
    expect(new Set(spelled.map((item) => item.principal))).toEqual(new Set([null, "tenant-a", "tenant-b"]));
    expect(new Set(spelled.map((item) => item.on))).toEqual(new Set(["runtime", "gateway", "runtime-family"]));
    expect(spelled.length).toBeGreaterThanOrEqual(9);
    for (const item of spelled) expect(item.refusedBy).toContain(ONE_SPELLING);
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

  it("has no answer for a request that holds the tag in two spellings", () => {
    const twice: GuardRequest = {
      action: TAG,
      resource: RUNTIME,
      context: {
        [PRINCIPAL_TAG]: "tenant-a",
        [RESOURCE_TAG]: "tenant-a",
        "aws:TagKeys": ["tenant-id", "Tenant-Id"],
        [REQUEST_TAG]: "tenant-a",
        "aws:RequestTag/Tenant-Id": "tenant-b",
      },
    };
    // IAM compares one of the two values with the principal's tenant. The guard keeps another
    // tenant from sending such a request (the first statement refuses it before that matters),
    // and cannot keep a resource's own tenant from it, nor a create.
    expect(() => refusedBy(guard, twice)).toThrow(/in two spellings/);
    const byAnotherTenant = { ...twice, context: { ...twice.context, [PRINCIPAL_TAG]: "tenant-b" } };
    expect(refusedBy(guard.filter((statement) => statement.Sid === STAYS), byAnotherTenant)).toEqual([STAYS]);
    const created = { ...twice, action: TENANT_TAG_GUARD_CREATE_ACTIONS[0], resource: "*" };
    expect(() => refusedBy(guard, created)).toThrow(/in two spellings/);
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
    // A statement on a resource: `*` is any run of characters and `?` exactly one. A create is
    // authorized against `*`, which only a statement on every resource names.
    const statement = (resource: string): GuardStatement => ({ Sid: "S", Effect: "Deny", Action: "x:Do", Resource: resource });
    const on = (resource: string): GuardRequest => ({ action: "x:Do", resource, context: {} });
    expect(refusedBy([statement("arn:aws:x:*:*:thing/*")], on("arn:aws:x:eu-west-1:444444444444:thing/abc"))).toEqual(["S"]);
    expect(refusedBy([statement("arn:aws:x:*:*:thing/*")], on("arn:aws:x:eu-west-1:444444444444:thing/*"))).toEqual(["S"]);
    expect(refusedBy([statement("arn:aws:x:*:*:thing/*")], on("*"))).toEqual([]);
    expect(refusedBy([statement("*")], on("*"))).toEqual(["S"]);
    expect(refusedBy([statement("arn:aws:x:*:*:thing/??*")], on("arn:aws:x:eu-west-1:444444444444:thing/ab"))).toEqual(["S"]);
    expect(refusedBy([statement("arn:aws:x:*:*:thing/??*")], on("arn:aws:x:eu-west-1:444444444444:thing/*"))).toEqual([]);
  });
});
