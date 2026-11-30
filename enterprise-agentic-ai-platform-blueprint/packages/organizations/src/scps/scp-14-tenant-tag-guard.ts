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
 *   - TheTenantTagStaysWithItsTenant: on one that exists, a tag that is
 *     there is set or removed only by a principal whose own `tenant-id` tag
 *     equals it.
 *   - TheTenantTagIsSetToItsOwnTenant: a tenant principal sets the tag only
 *     to its own tenant, in a tag request and in the tags of a create.
 *   - OnlyATenantPrincipalChangesTheTenantTag: on one that exists, a
 *     principal without a `tenant-id` tag does not set or remove a tag that
 *     is there.
 *   - TheTenantTagHasOneSpelling: nobody sets or removes the tag under
 *     another spelling, such as `Tenant-Id`, or creates a Runtime or a
 *     Gateway with it.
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
 *   - Nobody the SCP binds names the tag only under another spelling, in a
 *     tag request or in the create of a Runtime or a Gateway.
 *   - A principal the SCP does not bind (the management account, a
 *     service-linked role): nothing here applies to it.
 * The conformance suite holds this table request by request
 * (tests/conformance/fixtures/tenant-tag-guard-cases.json).
 *
 * Why spelling matters. IAM reads a condition key such as
 * `aws:RequestTag/tenant-id` or `aws:ResourceTag/tenant-id` in any spelling
 * of the tag key, and compares the tag keys of a request (`aws:TagKeys`)
 * exactly (IAM User Guide, "AWS global condition context keys"). AgentCore
 * keeps a tag in another spelling as a tag of its own: a Runtime that
 * carries `tenant-id` and is sent `Tenant-Id` then carries both (measured
 * 2026-11-30; its developer guide calls tag keys not case sensitive). The
 * tag keys of an IAM role or user are not case sensitive: there the second
 * spelling replaces the first. So:
 *   - a request that names the tag only as `Tenant-Id` is not seen by a
 *     statement that compares the request's keys exactly, and what it
 *     writes stands beside the tenant tag. A statement that reads
 *     `aws:ResourceTag/tenant-id` then has two tags to read, and which of
 *     them it reads is neither documented nor measured: another tenant's
 *     value there could pass for the resource's tenant.
 *     TheTenantTagHasOneSpelling refuses every such request, whoever sends
 *     it, in a tag request and in the tags of a create;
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
 *     it. Every role such a stack creates is then a principal of that
 *     tenant for this guard;
 *   - the tag is set when the Runtime or Gateway is created. One that names
 *     no tenant can be given one only by a principal without a tenant tag.
 *
 * What is documented, what was measured, and what was not:
 *   - Documented (Service Authorization Reference, read 2026-11-29):
 *     `TagResource` on a Runtime or a Gateway supports `aws:RequestTag`,
 *     `aws:ResourceTag` and `aws:TagKeys`, and `UntagResource` the last two.
 *     `CreateAgentRuntime`, `CreateHarness` and `CreateGateway` support
 *     `aws:RequestTag` and `aws:TagKeys`, and name no resource type.
 *   - Measured (2026-11-30, for a Runtime and for a Gateway, without an SCP:
 *     the statements were the identity policy of probe roles): a create is
 *     authorized against the family taken literally, `.../runtime/*` or
 *     `.../gateway/*`. Not against `*`, and not against the new resource's
 *     own ARN. That holds for the create action and for the `TagResource`
 *     that authorizes its tags, and that tag request carries the request's
 *     tags as the resource's own: `aws:ResourceTag/tenant-id` holds the
 *     value the create asks for. So for IAM "a tag that is there" is also
 *     true of a resource that is only being created. What follows for the
 *     statements:
 *       1. the first and the third statement and the claim statement name
 *          ids of two characters or more (`runtime/??*`), which every id is
 *          and the family taken literally is not. On the whole family the
 *          first and the third refused the tagged create of every principal
 *          without a tenant tag, a stock CloudFormation execution role
 *          included;
 *       2. the value statement and the spelling statement name the whole
 *          family, so they hold the tags of a create as they hold a tag
 *          request. A create that names the tag only under another spelling
 *          is refused, whoever sends it;
 *       3. the create statement stands on `*`, which covers the family and
 *          whatever a harness's create is authorized against (not measured).
 *   - Measured (same day): a tag request on a Runtime or Gateway that exists
 *     is authorized against that resource's own ARN, which is the resource
 *     the Service Authorization Reference lists for it. The first and the
 *     third statement rest on that: a tag request that named the family for
 *     a resource that exists would not be seen by them. The tag request for
 *     the workload identity that a Runtime's create makes names that
 *     workload identity's own ARN, which no statement here names.
 *   - How far the measurement goes. The requests on a Runtime, a Gateway, a
 *     role and a session were sent while the first and the third statement
 *     still named the whole family. In the present form five creates were
 *     measured again: a principal without a tenant tag creates a Runtime and
 *     a Gateway for a tenant and is refused a Gateway under another
 *     spelling, and a tenant principal creates a Gateway for its own tenant
 *     and is refused one for another tenant. The requests on a resource that
 *     exists were not sent again in the present form: they name an id, which
 *     both forms cover.
 *   - Documented (same reference): `UpdateHarness` also authorizes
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
 *   - The IAM policy simulator answers how IAM reads each statement for the
 *     requests of `tests/conformance/fixtures/tenant-tag-guard-cases.json`
 *     (`tests/bootstrap`, on request). It does not say what a service puts
 *     into a request, which is what was measured.
 *   - Not measured: the statements inside an SCP; a create through
 *     CloudFormation with stack tags (its handler sends the same create
 *     under the execution role); a request that holds the tag in two
 *     spellings in a create; and CloudFormation creating a role with stack
 *     tags under the principal tag statements.
 *   - Not measured either: against which resource the tags of a harness's
 *     create, or of a Runtime endpoint that is created on its own, are
 *     authorized. Only the create statement is known to see a harness's
 *     create. Should such a tag request name an id (the Runtime a harness
 *     manages, an endpoint under a Runtime's id) and carry the tag it asks
 *     for, the first and the third statement refuse it for a principal
 *     without a tenant tag, as they refused a Runtime's create on the whole
 *     family.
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
 *   - A request that holds the tag in two spellings. IAM reads one of the
 *     two values and does not say which (IAM User Guide: the condition
 *     matches one spelling or the other, "but not both"). Measured on a
 *     Runtime that exists, sent by its own tenant: with its own tenant in
 *     both spellings the request passes, and the Runtime then carries two
 *     tags; with another tenant's value under the other spelling it was
 *     refused. Not measured: another tenant's value under `tenant-id` beside
 *     its own under the other spelling, any such request in a create, and
 *     which tag a statement reads on a resource that carries both spellings
 *     with two values (a principal without a tenant tag can make that
 *     state).
 *   - A change of the tag is seen late. For up to about two minutes after a
 *     tenant tag is set or removed, the authorization of a tag request can
 *     still answer for the tag as it was (measured: the last such answer
 *     came 119 seconds after the change). In that time a tenant that removed
 *     its tag can put it back, and a principal without a tenant tag can be
 *     refused on a resource whose tag was just removed. No way to take a
 *     resource over through it was found: while the earlier tag is seen,
 *     only that tenant writes, and only its own value.
 *   - A resource's own tenant can remove the tag from it. It then names no
 *     tenant, and once the change is seen that tenant cannot put the tag
 *     back.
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
 * SCP reaches, and the family taken literally (`runtime/*`, `gateway/*`),
 * which is the resource a create and its tags are authorized against. A
 * Runtime's endpoints match the first pattern too; the portal reads no tag
 * of an endpoint. The value statement and the spelling statement use these:
 * they hold the tags of a create as they hold a tag request.
 */
export const TENANT_TAG_GUARD_RESOURCES: readonly string[] = [
  "arn:aws:bedrock-agentcore:*:*:runtime/*",
  "arn:aws:bedrock-agentcore:*:*:gateway/*",
];

/**
 * Every Runtime and Gateway that exists: an id of two characters or more,
 * which every id is (a name, a hyphen and ten characters; by the patterns of
 * the API reference the shortest id has twelve). What the patterns leave out
 * is an id of fewer than two characters, and with it the string `runtime/*`
 * or `gateway/*` taken literally. A tag request on that string is not about
 * a resource that exists: it is how AgentCore authorizes the tags of a
 * create, and it carries the tag the create asks for as the resource's own
 * (measured, see the header). The three statements that ask whether a tag is
 * there use these: the first, the third and the claim statement. On a
 * resource that is only being created they would read the request's own tag.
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
    // On a Runtime or Gateway that exists, and only for a tag that is there.
    // One that carries no tag is the business of the claim statement. The
    // family taken literally is left out, because that is what the tag
    // request of a create names, and it carries the tag it asks for as the
    // resource's own (measured, see the header). The condition on the
    // resource tag does not tell a create from a resource that exists; the
    // resources do. On the whole family this statement refused every tagged
    // create whose tenant was not the principal's own, and so every tagged
    // create by a principal without a tenant tag. The value statement holds
    // the tags of a create instead.
    {
      Sid: "TheTenantTagStaysWithItsTenant",
      Effect: "Deny",
      Action: [...tagActions],
      Resource: [...TENANT_TAG_GUARD_CLAIMABLE_RESOURCES],
      Condition: {
        "ForAnyValue:StringEquals": namesTheTag,
        Null: { [resourceTag]: "false" },
        StringNotEquals: { [resourceTag]: ownTenant },
      },
    },
    // Binds a tenant principal only. A principal without a tenant tag names
    // no tenant of its own to compare with: it is refused on a tag that is
    // there by the statements around this one, and assigns a tenant to what
    // names none. On the whole family, the string taken literally included:
    // this is the statement that sees the tags of a create.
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
    // makes of a variable that has no value. On the resources of the first
    // statement, for the same reason: on the whole family it refused the
    // tagged create of every principal without a tenant tag.
    {
      Sid: "OnlyATenantPrincipalChangesTheTenantTag",
      Effect: "Deny",
      Action: [...tagActions],
      Resource: [...TENANT_TAG_GUARD_CLAIMABLE_RESOURCES],
      Condition: {
        "ForAnyValue:StringEquals": namesTheTag,
        Null: { [principalTag]: "true", [resourceTag]: "false" },
      },
    },
    // A request that names the tag in some spelling and not in this one. The
    // two conditions are on the same key, so a request that names no tag at
    // all (for which the second alone would hold) is not refused. On the
    // whole family: a create that names the tag only under another spelling
    // is refused through its tag request, whoever sends it.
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
    // The create action itself. The statements above name tag actions, so
    // they see the tag request that comes with a create and not the create.
    // A Runtime's and a Gateway's create were measured to be authorized
    // against the family taken literally; `*` covers that, and whatever a
    // harness's create is authorized against. A request without the tag is
    // let through: the checks that an update of a harness or a Gateway makes
    // under these action names carry none.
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
  // key makes a long policy. With the default key it is 3,163 characters.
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
