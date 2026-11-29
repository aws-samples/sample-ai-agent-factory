/**
 * SCP-14: tenant-tag guard for accounts that several tenants share. Opt-in.
 *
 * The reference model is one Workstream cell per account, and there the
 * account says whose an AgentCore Runtime is. When cells of several tenants
 * share one account, the Agent Factory Portal takes the tenant from the
 * Runtime's own `tenant-id` tag, so the tag is an authority: whoever can set
 * it decides which tenant's responders may contain the Runtime. This SCP ties
 * the tag to the tenant of whoever sets it.
 *
 * Runtime tag statements, on AgentCore Runtimes:
 *   - TheTenantTagStaysWithItsTenant: the tag of a Runtime is set or removed
 *     only by a principal whose own `tenant-id` tag equals the Runtime's.
 *   - TheTenantTagIsSetToItsOwnTenant: a principal sets the tag only to its
 *     own tenant.
 *   - OnlyATenantPrincipalChangesTheTenantTag: a principal without a
 *     `tenant-id` tag does not set or remove the tag at all.
 *   - TheTenantTagHasOneSpelling: nobody sets or removes the tag under
 *     another spelling, such as `Tenant-Id`.
 * The first two are the two statements of docs/AGENT_FACTORY_PORTAL.md
 * ("Accounts shared by several tenants"), byte for byte; a conformance test
 * keeps the guide and this module equal.
 *
 * Principal tag statements, which bind only a principal that carries the tag:
 *   - ATenantPrincipalNamesOnlyItsOwnTenant: it tags a role, a user or a
 *     session only with its own tenant.
 *   - ATenantPrincipalDoesNotRemoveATenant: it removes the tag from no role
 *     or user, in any spelling.
 *   - WhatATenantPrincipalCreatesIsItsTenants: a role or user it creates
 *     carries its own tenant from the start.
 * Without these three a tenant's deployment role that may tag roles could
 * name itself, or a role it creates, as another tenant and then pass the
 * Runtime tag statements.
 *
 * Why spelling matters (IAM User Guide, "AWS global condition context keys"
 * and "Tags for IAM resources"). A condition key such as
 * `aws:ResourceTag/tenant-id` reads a tag whose key is `tenant-id` in any
 * spelling, one of them when there are two. The tag keys of a request
 * (`aws:TagKeys`) are compared exactly. And the tag keys of an IAM role or
 * user are not case sensitive. So:
 *   - a request that removes `TENANT-ID` from a role removes the role's
 *     tenant tag, and an exact comparison would not see it. The statement
 *     about removing reads the request's keys in any spelling;
 *   - a principal of another tenant could add `Tenant-Id` with its own
 *     tenant to a Runtime: the first statement does not see that request as
 *     one about the tag, and the second finds the value to be the principal's
 *     own. A Runtime with two spellings then has no single tenant tag for
 *     the first statement to compare. TheTenantTagHasOneSpelling refuses
 *     every request that names the tag only under another spelling, so no
 *     other tenant can bring a second spelling onto a Runtime.
 * A Runtime that already carries a second spelling when the guard is attached
 * is outside it: remove that tag first.
 *
 * It is attached to named accounts only, never to an OU. In an account with
 * one tenant no principal carries the tag, and the guard would refuse every
 * change of a Runtime's tenant tag there. `OrganizationConstruct` attaches it
 * to the account ids the operator names and to nothing else, and it is not
 * part of `buildScpSet`.
 *
 * What the operator must have in place in a guarded account:
 *   - each tenant's deployment role (the CloudFormation execution role of
 *     that tenant's pipeline) carries `tenant-id`, so one such role per
 *     tenant;
 *   - each tenant stack carries the `tenant-id` stack tag, as the
 *     blueprint's stacks do, so the roles the stack creates carry it;
 *   - the tag is set when the Runtime is created. By the first statement a
 *     Runtime that has no tag cannot be given one later, by anyone the SCP
 *     binds.
 *
 * What is documented, and what is not yet measured:
 *   - Documented (IAM User Guide, "Policy variables with no value"): for a
 *     principal without the tag, `StringNotEquals` against
 *     `${aws:PrincipalTag/tenant-id}` matches, so the first two statements
 *     already refuse it. The third says so without a variable.
 *   - Documented (Service Authorization Reference): CreateAgentRuntime also
 *     authorizes `bedrock-agentcore:TagResource`. If AgentCore evaluates that
 *     with the request's tag keys while the new Runtime has no tag yet, the
 *     first statement refuses a create that carries the tag, whoever sends
 *     it. Measure this first in a guarded account. The pattern AWS publishes
 *     for this kind of guard binds its first statement only to a resource
 *     that already carries the tag
 *     (`"Null": {"aws:ResourceTag/<key>": "false"}`); that variant lets a
 *     tenant claim a Runtime that has no tag, which the portal's design
 *     decided against.
 *   - Checked with the IAM policy simulator (`tests/bootstrap`, on request):
 *     how IAM reads each statement for the requests of
 *     `tests/conformance/fixtures/tenant-tag-guard-cases.json`.
 *   - Not measured: the statements inside an SCP (the first two were measured
 *     in a session policy), whether AgentCore keeps two spellings of a tag
 *     key apart, and CloudFormation creating a role with stack tags under the
 *     principal tag statements.
 *
 * What it does not close: the tenant tag of a principal is assigned by the
 * account's principals that carry none (administrators, bootstrap roles). A
 * role without the tag that a tenant can assume or re-trust is outside the
 * guard, and the principal tag statements constrain the value a tenant
 * principal writes, not which role it writes it to. A Runtime's own tenant
 * can still remove the tag from its own Runtime, which then names no tenant.
 *
 * Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
 * SPDX-License-Identifier: MIT-0
 */
import { toScpDefinition, type ScpDefinition } from "./index";

/** Name of the SCP, as the portal reports it when it finds the guard. */
export const TENANT_TAG_GUARD_POLICY_NAME = "AgenticAI-SCP-14-TenantTagGuard";

/** The tag that names the tenant, on a Runtime and on a principal. */
export const TENANT_TAG_GUARD_DEFAULT_TAG_KEY = "tenant-id";

/** Every AgentCore Runtime, in any account and Region the SCP reaches. */
export const TENANT_TAG_GUARD_RUNTIME_RESOURCE =
  "arn:aws:bedrock-agentcore:*:*:runtime/*";

/** Sids of the four Runtime tag statements, in the order they are emitted. */
export const TENANT_TAG_GUARD_RUNTIME_SIDS: readonly string[] = [
  "TheTenantTagStaysWithItsTenant",
  "TheTenantTagIsSetToItsOwnTenant",
  "OnlyATenantPrincipalChangesTheTenantTag",
  "TheTenantTagHasOneSpelling",
];

/** Sids of the three principal tag statements, in the order they are emitted. */
export const TENANT_TAG_GUARD_PRINCIPAL_SIDS: readonly string[] = [
  "ATenantPrincipalNamesOnlyItsOwnTenant",
  "ATenantPrincipalDoesNotRemoveATenant",
  "WhatATenantPrincipalCreatesIsItsTenants",
];

/**
 * A tag key this module writes into condition keys and a policy variable:
 * letters, digits and `_ . : -`, starting with a letter or digit, at most 128
 * characters. Narrower than what IAM accepts as a tag key, on purpose.
 */
const TAG_KEY = /^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$/;

export interface Scp14Options {
  /** The tag that names the tenant. Default `tenant-id`, the key the portal reads. */
  readonly tagKey?: string;
  /**
   * Emit the three principal tag statements. Default true. Without them the
   * guard holds only while no tenant principal can tag or create a role, a
   * user or a session. The portal reports the guard as found only when every
   * statement is attached.
   */
  readonly protectPrincipalTenantTag?: boolean;
}

/** One statement of the guard, as it stands in the SCP body. */
export type TenantTagGuardStatement = Readonly<Record<string, unknown>>;

function resolveTagKey(tagKey: string | undefined): string {
  // Only an absent key means the default; anything else must be a key.
  const key = tagKey === undefined ? TENANT_TAG_GUARD_DEFAULT_TAG_KEY : tagKey;
  if (
    typeof key !== "string" ||
    !TAG_KEY.test(key) ||
    key.toLowerCase().startsWith("aws:")
  ) {
    throw new Error(
      "SCP-14: tagKey must be letters, digits and _ . : - (starting with a letter or digit, at most 128 characters) and must not start with 'aws:'.",
    );
  }
  return key;
}

/**
 * The guard's statements, in order. Also what the portal looks for when it
 * reports whether a shared account is guarded: the conformance suite writes
 * this list to tests/conformance/fixtures/tenant-tag-guard.json and the
 * portal's own copy is kept equal to that file.
 */
export function tenantTagGuardStatements(
  opts: Scp14Options = {},
): readonly TenantTagGuardStatement[] {
  const key = resolveTagKey(opts.tagKey);
  if (
    opts.protectPrincipalTenantTag !== undefined &&
    typeof opts.protectPrincipalTenantTag !== "boolean"
  ) {
    throw new Error("SCP-14: protectPrincipalTenantTag must be a boolean.");
  }
  const principalTag = `aws:PrincipalTag/${key}`;
  const requestTag = `aws:RequestTag/${key}`;
  const resourceTag = `aws:ResourceTag/${key}`;
  const ownTenant = `\${${principalTag}}`;
  // The request names the tenant tag, whatever else it names.
  const namesTheTag = { "aws:TagKeys": [key] };

  const statements: TenantTagGuardStatement[] = [
    // The first two: key order and value shapes are those of the guide.
    {
      Sid: "TheTenantTagStaysWithItsTenant",
      Effect: "Deny",
      Action: ["bedrock-agentcore:TagResource", "bedrock-agentcore:UntagResource"],
      Resource: TENANT_TAG_GUARD_RUNTIME_RESOURCE,
      Condition: {
        "ForAnyValue:StringEquals": namesTheTag,
        StringNotEquals: { [resourceTag]: ownTenant },
      },
    },
    {
      Sid: "TheTenantTagIsSetToItsOwnTenant",
      Effect: "Deny",
      Action: "bedrock-agentcore:TagResource",
      Resource: TENANT_TAG_GUARD_RUNTIME_RESOURCE,
      Condition: {
        Null: { [requestTag]: "false" },
        StringNotEquals: { [requestTag]: ownTenant },
      },
    },
    // No variable here: a principal without the tag is refused whatever IAM
    // makes of a variable that has no value.
    {
      Sid: "OnlyATenantPrincipalChangesTheTenantTag",
      Effect: "Deny",
      Action: ["bedrock-agentcore:TagResource", "bedrock-agentcore:UntagResource"],
      Resource: TENANT_TAG_GUARD_RUNTIME_RESOURCE,
      Condition: {
        "ForAnyValue:StringEquals": namesTheTag,
        Null: { [principalTag]: "true" },
      },
    },
    // A request that names the tag in some spelling and not in this one. The
    // two conditions are on the same key, so a request that names no tag at
    // all (for which the second alone would hold) is not refused.
    {
      Sid: "TheTenantTagHasOneSpelling",
      Effect: "Deny",
      Action: ["bedrock-agentcore:TagResource", "bedrock-agentcore:UntagResource"],
      Resource: TENANT_TAG_GUARD_RUNTIME_RESOURCE,
      Condition: {
        "ForAnyValue:StringEqualsIgnoreCase": namesTheTag,
        "ForAllValues:StringNotEquals": namesTheTag,
      },
    },
  ];
  if (opts.protectPrincipalTenantTag ?? true) {
    // Each binds only a principal that carries the tag, so the variable
    // always has a value and the account's own administrators stay free to
    // assign tenants.
    statements.push(
      {
        Sid: "ATenantPrincipalNamesOnlyItsOwnTenant",
        Effect: "Deny",
        Action: ["iam:TagRole", "iam:TagUser", "sts:TagSession"],
        Resource: "*",
        Condition: {
          Null: { [principalTag]: "false", [requestTag]: "false" },
          StringNotEquals: { [requestTag]: ownTenant },
        },
      },
      // The tag keys of a role or user are not case sensitive: removing
      // `TENANT-ID` removes the tag, so the request is read in any spelling.
      {
        Sid: "ATenantPrincipalDoesNotRemoveATenant",
        Effect: "Deny",
        Action: ["iam:UntagRole", "iam:UntagUser"],
        Resource: "*",
        Condition: {
          "ForAnyValue:StringEqualsIgnoreCase": namesTheTag,
          Null: { [principalTag]: "false" },
        },
      },
      // A request without the tag also differs from the principal's tenant,
      // so a role or user created without it is refused.
      {
        Sid: "WhatATenantPrincipalCreatesIsItsTenants",
        Effect: "Deny",
        Action: ["iam:CreateRole", "iam:CreateUser"],
        Resource: "*",
        Condition: {
          Null: { [principalTag]: "false" },
          StringNotEquals: { [requestTag]: ownTenant },
        },
      },
    );
  }
  return statements;
}

export function scp14TenantTagGuard(opts: Scp14Options = {}): ScpDefinition {
  return toScpDefinition(
    "scp-14",
    TENANT_TAG_GUARD_POLICY_NAME,
    "In an account several tenants share, the tenant tag of an AgentCore Runtime is set or removed only by a principal of the Runtime's own tenant, and a tenant principal cannot name itself, or what it creates, as another tenant (Agent Factory Portal).",
    {
      Version: "2012-10-17",
      // A copy of its own, so that nothing a caller does to one body reaches
      // another statement or the next body.
      Statement: JSON.parse(
        JSON.stringify(tenantTagGuardStatements(opts)),
      ) as Record<string, unknown>[],
    },
  );
}
