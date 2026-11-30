/**
 * SCP-14: tenant-tag guard for accounts that several tenants share. Opt-in.
 *
 * The reference model is one Workstream cell per account, and there the
 * account says whose an AgentCore Runtime or Tool Gateway is. When cells of
 * several tenants share one account, the Agent Factory Portal takes the
 * tenant from the resource's own `tenant-id` tag, so the tag is an authority:
 * whoever can write it decides which tenant reads the resource, and which
 * tenant's responders may contain a Runtime. This SCP ties the tag to the
 * tenant of whoever writes it.
 *
 * Resource tag statements, on AgentCore Runtimes and Tool Gateways:
 *   - TheTenantTagStaysWithItsTenant: a tag that is there is set or removed
 *     only by a principal whose own `tenant-id` tag equals it.
 *   - TheTenantTagIsSetToItsOwnTenant: a tenant principal sets the tag only
 *     to its own tenant.
 *   - OnlyATenantPrincipalChangesTheTenantTag: a principal without a
 *     `tenant-id` tag does not set or remove a tag that is there.
 *   - TheTenantTagHasOneSpelling: nobody sets or removes the tag under
 *     another spelling, such as `Tenant-Id`.
 *   - NoTenantPrincipalClaimsWhatNamesNoTenant: a tenant principal gives no
 *     tenant, its own included, to a Runtime or Gateway that carries none.
 *   - ATenantPrincipalCreatesOnlyForItsOwnTenant: a tenant principal creates
 *     a Runtime, a Gateway or a harness with its own tenant or with no
 *     tenant tag, never with another tenant's. (The tags of a harness become
 *     those of the Runtime it manages.)
 * docs/AGENT_FACTORY_PORTAL.md ("Accounts shared by several tenants") shows
 * every statement of the guard, and a conformance test keeps the guide and
 * this module equal.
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
 * resource tag statements.
 *
 * What each kind of principal can do to the tag of a Runtime or Gateway:
 *   - A tenant principal (it carries `tenant-id`): create one with its own
 *     tenant, or with none; set its own tenant again on one that names it;
 *     remove the tag from one that names it. Nothing else: not another
 *     tenant's value, not on another tenant's resource, and not on a
 *     resource that names no tenant.
 *   - A principal without the tag that the SCP binds (an administrator, a
 *     deployment pipeline that serves several tenants): create one with any
 *     tenant, and give a tenant to one that names none. That is how a tenant
 *     is assigned, as it is for a role. It cannot change or remove a tag
 *     that is there.
 *   - A principal the SCP does not bind (the management account, a
 *     service-linked role): nothing here applies to it.
 * The conformance suite holds this table request by request
 * (tests/conformance/fixtures/tenant-tag-guard-cases.json).
 *
 * Why spelling matters. The AgentCore developer guide ("Tagging AgentCore
 * resources") says that tag keys are not case sensitive and that a tag with
 * an existing key overwrites its value, so a request that names `Tenant-Id`
 * writes the tenant tag. IAM reads a condition key such as
 * `aws:RequestTag/tenant-id` or `aws:ResourceTag/tenant-id` in any spelling
 * of the tag key, and compares the tag keys of a request (`aws:TagKeys`)
 * exactly (IAM User Guide, "AWS global condition context keys"). The tag
 * keys of an IAM role or user are not case sensitive either. So:
 *   - a request that names the tag only as `Tenant-Id` is not seen by a
 *     statement that compares the request's keys exactly.
 *     TheTenantTagHasOneSpelling refuses every such request, whoever sends
 *     it, so no other tenant can write the tag under another spelling;
 *   - a request that removes `TENANT-ID` from a role removes the role's
 *     tenant tag. The statement about removing reads the request's keys in
 *     any spelling.
 * A Runtime or Gateway that already carries the tag under another spelling
 * when the guard is attached is outside it: remove that tag first.
 *
 * It is attached to named accounts only, never to an OU. In an account with
 * one tenant no principal carries the tag, and nobody could change a tenant
 * tag that is there. `OrganizationConstruct` attaches it to the account ids
 * the operator names and to nothing else, and it is not part of
 * `buildScpSet`.
 *
 * What the operator must have in place in a guarded account:
 *   - whoever deploys for one tenant only carries that tenant's `tenant-id`
 *     (a CloudFormation execution role of that tenant's pipeline, a
 *     GatewayAdmin role). A role that deploys for several tenants carries no
 *     tenant tag: the guard then trusts it to name the right tenant, so the
 *     pipeline behind it must decide which tenant a stack names;
 *   - each tenant stack carries the `tenant-id` stack tag, as the
 *     blueprint's stacks do, so the roles a tenant principal creates carry
 *     it;
 *   - the tag is set when the Runtime or Gateway is created. One that names
 *     no tenant can be given one only by a principal without a tenant tag.
 *
 * What is documented, and what is not yet measured:
 *   - Documented (Service Authorization Reference, read 2026-11-29):
 *     `TagResource` on a Runtime or a Gateway supports `aws:RequestTag`,
 *     `aws:ResourceTag` and `aws:TagKeys`, and `UntagResource` the last two.
 *     `CreateAgentRuntime`, `CreateHarness` and `CreateGateway` name no
 *     resource type, so they are authorized against `*`, with
 *     `aws:RequestTag` and `aws:TagKeys` and without `aws:ResourceTag`. A
 *     statement on a Runtime's ARN therefore never matches the create
 *     action, which is why the create statement stands on `*`.
 *   - Documented (same): `UpdateHarness` also authorizes
 *     `CreateAgentRuntime`, and `UpdateGateway` `CreateGateway`. Such a check
 *     carries no tag, so the create statement binds only a request that
 *     names the tenant, and a create without the tag is let through.
 *   - Documented (AgentCore developer guide, harness operations): the
 *     Runtime a harness manages gets the tags of `CreateHarness`; tags set
 *     on the harness later stay on the harness.
 *   - Documented (IAM User Guide, "Policy variables with no value"): for a
 *     principal without the tag, `StringNotEquals` against
 *     `${aws:PrincipalTag/tenant-id}` matches, so the first statement
 *     already refuses it on a tag that is there. The third says so without
 *     a variable.
 *   - Not documented: against which resource AgentCore authorizes the
 *     `TagResource` it lists for each create. For workload identities it was
 *     observed live (2026-09-23) to be the family taken literally,
 *     `.../workload-identity/*`. The statements are written for the three
 *     possibilities:
 *       1. no such check on a Runtime or Gateway: only the create statement
 *          applies to a create;
 *       2. a check on the literal `runtime/*` or `gateway/*`: the first and
 *          third statement need a tag that is there, and the claim statement
 *          names ids of two characters or more, which that string is not, so
 *          a create passes; the value and the spelling are still held;
 *       3. a check on the new resource's own ARN: the claim statement then
 *          refuses a tenant principal's create that carries the tag, while a
 *          principal without a tenant tag still creates. Should that be
 *          measured, tenants deploy through a role without a tenant tag, or
 *          the claim statement goes (the owner's decision).
 *     Measure it first in a guarded account.
 *   - Checked with the IAM policy simulator (`tests/bootstrap`, on request):
 *     how IAM reads each statement for the requests of
 *     `tests/conformance/fixtures/tenant-tag-guard-cases.json`.
 *   - Not measured: the statements inside an SCP (two earlier ones were
 *     measured in a session policy), what AgentCore does with a request that
 *     holds the tag in two spellings, and CloudFormation creating a role
 *     with stack tags under the principal tag statements.
 *
 * What it does not close:
 *   - The tenant tag of a principal is assigned by the account's principals
 *     that carry none (administrators, bootstrap roles), and such a
 *     principal may also create a Runtime or Gateway for any tenant and give
 *     a tenant to one that names none. A role without the tag that a tenant
 *     can assume, re-trust or pass to a service is outside the guard. That
 *     includes a CloudFormation execution role without a tenant tag that
 *     tenants deploy through: it creates for whatever tenant a stack names,
 *     so only a deployment role of its own, tagged with its tenant, keeps a
 *     tenant from creating for another.
 *   - A session tag wins over a role's tag, and this policy binds only the
 *     account's own principals. A role that a tenant creates or re-trusts
 *     for a principal outside the account (another account, or an OIDC or
 *     SAML provider) can be assumed with `tenant-id` set to another tenant,
 *     and that session passes these statements as that tenant: it can
 *     remove that tenant's tag and create for it. It cannot take a resource
 *     over: a tenant principal gives no tenant to what names none. No
 *     service control policy can refuse the outside caller; a resource
 *     control policy on `sts:TagSession` could, and is not part of this
 *     guard.
 *   - The principal tag statements constrain the value a tenant principal
 *     writes, not which role it writes it to.
 *   - A request that holds the tag in two spellings: IAM reads one of the
 *     two values. Another tenant is refused before that matters; a
 *     resource's own tenant, or a create, is not.
 *   - A tenant principal can create with the tag under another spelling
 *     (its own tenant only). The portal then reads no tenant for it.
 *   - A resource's own tenant can remove the tag from it. It then names no
 *     tenant, and that tenant cannot put the tag back.
 *   - The statements name `arn:aws:` resources: an organization in another
 *     partition needs them rendered for it.
 *
 * Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
 * SPDX-License-Identifier: MIT-0
 */
import {
  SCP_BODY_HARD_LIMIT,
  toScpDefinition,
  type ScpDefinition,
} from "./index";

/** Name of the SCP, as the portal reports it when it finds the guard. */
export const TENANT_TAG_GUARD_POLICY_NAME = "AgenticAI-SCP-14-TenantTagGuard";

/** The tag that names the tenant, on a Runtime, a Gateway and a principal. */
export const TENANT_TAG_GUARD_DEFAULT_TAG_KEY = "tenant-id";

/**
 * Every AgentCore Runtime and Tool Gateway, in any account and Region the
 * SCP reaches. A Runtime's endpoints match the first pattern too; the portal
 * reads no tag of an endpoint.
 */
export const TENANT_TAG_GUARD_RESOURCES: readonly string[] = [
  "arn:aws:bedrock-agentcore:*:*:runtime/*",
  "arn:aws:bedrock-agentcore:*:*:gateway/*",
];

/**
 * Every Runtime and Gateway that exists: an id of two characters or more,
 * which every id is (a name, a hyphen and ten characters). What the patterns
 * leave out is the one string `runtime/*` or `gateway/*` taken literally. A
 * tag request on that string cannot be a claim of a resource that exists; it
 * is how AgentCore was seen to authorize the tags of a create (see the
 * header). Only the claim statement uses these.
 */
export const TENANT_TAG_GUARD_CLAIMABLE_RESOURCES: readonly string[] = [
  "arn:aws:bedrock-agentcore:*:*:runtime/??*",
  "arn:aws:bedrock-agentcore:*:*:gateway/??*",
];

/**
 * The actions that create a Runtime or a Gateway with tags. A harness is
 * among them because the Runtime it manages gets the tags of the request.
 */
export const TENANT_TAG_GUARD_CREATE_ACTIONS: readonly string[] = [
  "bedrock-agentcore:CreateAgentRuntime",
  "bedrock-agentcore:CreateHarness",
  "bedrock-agentcore:CreateGateway",
];

/** Sids of the six resource tag statements, in the order they are emitted. */
export const TENANT_TAG_GUARD_RESOURCE_SIDS: readonly string[] = [
  "TheTenantTagStaysWithItsTenant",
  "TheTenantTagIsSetToItsOwnTenant",
  "OnlyATenantPrincipalChangesTheTenantTag",
  "TheTenantTagHasOneSpelling",
  "NoTenantPrincipalClaimsWhatNamesNoTenant",
  "ATenantPrincipalCreatesOnlyForItsOwnTenant",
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
 * this list to `scp-14-tenant-tag-guard.statements.json` beside this module
 * (and to tests/conformance/fixtures/tenant-tag-guard.json), holds both equal
 * to it, and the portal's build takes the file from there.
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
  const tagActions = [
    "bedrock-agentcore:TagResource",
    "bedrock-agentcore:UntagResource",
  ];

  const statements: TenantTagGuardStatement[] = [
    // Only for a tag that is there. A resource without one is the business of
    // the claim statement, and a create has no tag yet: without the Null
    // condition this statement would refuse every create that carries the
    // tag, should AgentCore evaluate its tags as a tag request.
    {
      Sid: "TheTenantTagStaysWithItsTenant",
      Effect: "Deny",
      Action: [...tagActions],
      Resource: [...TENANT_TAG_GUARD_RESOURCES],
      Condition: {
        "ForAnyValue:StringEquals": namesTheTag,
        Null: { [resourceTag]: "false" },
        StringNotEquals: { [resourceTag]: ownTenant },
      },
    },
    // Binds a tenant principal only. A principal without a tenant tag names
    // no tenant of its own to compare with: it is refused on a tag that is
    // there by the statements around this one, and assigns a tenant to what
    // names none.
    {
      Sid: "TheTenantTagIsSetToItsOwnTenant",
      Effect: "Deny",
      Action: "bedrock-agentcore:TagResource",
      Resource: [...TENANT_TAG_GUARD_RESOURCES],
      Condition: {
        Null: { [principalTag]: "false", [requestTag]: "false" },
        StringNotEquals: { [requestTag]: ownTenant },
      },
    },
    // No variable here: a principal without the tag is refused whatever IAM
    // makes of a variable that has no value.
    {
      Sid: "OnlyATenantPrincipalChangesTheTenantTag",
      Effect: "Deny",
      Action: [...tagActions],
      Resource: [...TENANT_TAG_GUARD_RESOURCES],
      Condition: {
        "ForAnyValue:StringEquals": namesTheTag,
        Null: { [principalTag]: "true", [resourceTag]: "false" },
      },
    },
    // A request that names the tag in some spelling and not in this one. The
    // two conditions are on the same key, so a request that names no tag at
    // all (for which the second alone would hold) is not refused.
    {
      Sid: "TheTenantTagHasOneSpelling",
      Effect: "Deny",
      Action: [...tagActions],
      Resource: [...TENANT_TAG_GUARD_RESOURCES],
      Condition: {
        "ForAnyValue:StringEqualsIgnoreCase": namesTheTag,
        "ForAllValues:StringNotEquals": namesTheTag,
      },
    },
    // A resource that names no tenant is not claimed, and after its tag was
    // removed it is not taken over. Removing is not named: there is nothing
    // to remove.
    {
      Sid: "NoTenantPrincipalClaimsWhatNamesNoTenant",
      Effect: "Deny",
      Action: "bedrock-agentcore:TagResource",
      Resource: [...TENANT_TAG_GUARD_CLAIMABLE_RESOURCES],
      Condition: {
        "ForAnyValue:StringEquals": namesTheTag,
        Null: { [principalTag]: "false", [resourceTag]: "true" },
      },
    },
    // A create is authorized against `*`, so no statement above sees it. A
    // request without the tag is let through: the checks that an update of a
    // harness or a Gateway makes under these action names carry none.
    {
      Sid: "ATenantPrincipalCreatesOnlyForItsOwnTenant",
      Effect: "Deny",
      Action: [...TENANT_TAG_GUARD_CREATE_ACTIONS],
      Resource: "*",
      Condition: {
        Null: { [principalTag]: "false", [requestTag]: "false" },
        StringNotEquals: { [requestTag]: ownTenant },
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
  const guard = renderTenantTagGuard(opts);
  // The tag key stands in every condition key and in the variable, so a long
  // key makes a long policy. With the default key it is 3,155 characters.
  if (guard.bodyJson.length > SCP_BODY_HARD_LIMIT) {
    throw new Error(
      `SCP-14: with this tag key the policy is ${guard.bodyJson.length} characters, and AWS Organizations allows ${SCP_BODY_HARD_LIMIT}. Use a shorter tag key.`,
    );
  }
  return guard;
}

function renderTenantTagGuard(opts: Scp14Options): ScpDefinition {
  return toScpDefinition(
    "scp-14",
    TENANT_TAG_GUARD_POLICY_NAME,
    "In an account several tenants share: the tenant tag of an AgentCore Runtime or Tool Gateway is changed or removed only by a principal of the same tenant, and a tenant principal creates and tags only for its own tenant and cannot name itself, or what it creates, as another tenant. It binds requests of the account's own principals; it cannot refuse a session that was tagged from outside the account (Agent Factory Portal).",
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
