/**
 * OrganizationConstruct
 *
 * Emits the AWS Organization, OU hierarchy (Security, Shared Services,
 * AgenticAI-Platform, AgenticAI-Workloads, Sandbox), and SCPs 01-08
 * (SCP-03/04 only when explicit VPC endpoint ids are supplied — they are
 * VPC-mode controls).
 *
 * SCP ATTACHMENT STRATEGY (Phase 1, sandbox-first):
 *   - Sandbox OU:          every emitted SCP attached (soak before promotion).
 *   - AgenticAI-Workloads: attached iff `attachToWorkloadsOu: true`.
 * AWS Organizations allows at most 10 SCPs per target including
 * FullAWSAccess; synth fails if the emitted set would exceed it.
 *
 * The soak runs the four canonical denial tests against a real account under
 * Sandbox OU. Once those pass, a follow-up deployment with
 * `attachToWorkloadsOu: true` promotes the SCPs to the Workloads OU.
 *
 * ASSUMPTION: if the AWS Organization already exists, the caller should
 * construct `OrganizationConstruct` with `importExistingOrganization: true`
 * and `existingRootId`. Otherwise a new Organization is created (ALL
 * features enabled per spec §2.1.1).
 *
 * SCP SIZE ENFORCEMENT: every rendered body is checked against the 5000-char
 * soft limit (R-SCP-017). Violations fail synth.
 *
 * TENANT-TAG GUARD (SCP-14, opt-in): attached directly to the account ids the
 * operator names in `tenantTagGuardAccountIds`, and to no OU. It is for an
 * account that several tenants share; in an account with one tenant no
 * principal carries a tenant tag, and nobody could change the tenant tag a
 * Runtime or Tool Gateway carries. It is not one of the OU
 * policies, so it does not count against the nine an OU can hold. What is
 * attached directly to one account (protected-authority policies and this
 * one) is counted per account instead, and synth fails above nine.
 *
 * Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
 * SPDX-License-Identifier: MIT-0
 */
import { Annotations, Stack, Token } from "aws-cdk-lib";
import {
  CfnOrganization,
  CfnOrganizationalUnit,
  CfnPolicy,
} from "aws-cdk-lib/aws-organizations";
import { Construct } from "constructs";

import {
  PLATFORM_APPROVED_REGIONS,
  allowedModelArns,
} from "@agenticai/platform-baselines";

import {
  buildScpSet,
  scp14TenantTagGuard,
  type ScpDefinition,
  SCP_BODY_SOFT_LIMIT,
  SCP_BODY_HARD_LIMIT,
  SCP_MAX_ATTACHED_PER_TARGET,
} from "./scps";
import { validateProtectedAuthorityManifest } from "./protected-authority";
import { buildProtectedAuthorityPolicies } from "./protected-authority-policies";

/**
 * What the tenant-tag guard changes in a guarded account, and what "attached"
 * does not mean. Said once, at synthesis, to whoever attaches it.
 */
export const TENANT_TAG_GUARD_EFFECT =
  "In those accounts a principal that carries a tenant-id tag creates and tags an AgentCore Runtime or Tool Gateway only for its own tenant, and gives no tenant to one that names none. " +
  "It removes no tenant-id tag from one on which none is seen either: for some minutes after a tenant is assigned to a Runtime or Tool Gateway, that includes the resource's own tenant. " +
  "A principal without the tag (an administrator, a pipeline that deploys for several tenants) creates for any tenant and gives a tenant to one that names none, and can no longer change or remove a tenant-id tag that is there. " +
  "Nobody sets the tag under another spelling, such as Tenant-Id, on an AgentCore resource there, alone or beside tenant-id. " +
  "Whoever deploys for one tenant only must carry that tenant's tenant-id. " +
  "The guard binds requests of the account's own principals: a role that a tenant lets a principal outside the account assume can be assumed with another tenant's tenant-id as a session tag, and no service control policy refuses that. " +
  'See docs/AGENT_FACTORY_PORTAL.md, "Accounts shared by several tenants".';

/**
 * The account ids the tenant-tag guard is attached to: each exactly 12
 * digits, returned once each and in order, so the same accounts always give
 * the same template.
 */
function resolveTenantTagGuardAccountIds(accountIds: unknown): string[] {
  if (
    !Array.isArray(accountIds) ||
    accountIds.some(
      (account) => typeof account !== "string" || !/^[0-9]{12}$/.test(account),
    )
  ) {
    throw new Error(
      "tenantTagGuardAccountIds must be a list of exact 12-digit AWS account IDs.",
    );
  }
  return [...new Set(accountIds as string[])].sort();
}

/** The five OUs the construct creates directly under the root, by key. */
export type OrganizationalUnitKey =
  | "security"
  | "sharedServices"
  | "agenticaiPlatform"
  | "agenticaiWorkloads"
  | "sandbox";

/** OU names from spec §2.1.2. Override per key with `organizationalUnitNames`. */
export const DEFAULT_ORGANIZATIONAL_UNIT_NAMES: Readonly<
  Record<OrganizationalUnitKey, string>
> = {
  security: "Security",
  sharedServices: "SharedServices",
  agenticaiPlatform: "AgenticAI-Platform",
  agenticaiWorkloads: "AgenticAI-Workloads",
  sandbox: "AgenticAI-Sandbox",
};

/** AWS Organizations caps an OU name at 128 characters. */
const OU_NAME_MAX_LENGTH = 128;

function resolveOrganizationalUnitNames(
  overrides: Partial<Record<OrganizationalUnitKey, string>> | undefined,
): Record<OrganizationalUnitKey, string> {
  const names: Record<OrganizationalUnitKey, string> = {
    ...DEFAULT_ORGANIZATIONAL_UNIT_NAMES,
  };
  for (const [key, value] of Object.entries(overrides ?? {})) {
    if (value === undefined) continue;
    if (
      !Object.prototype.hasOwnProperty.call(
        DEFAULT_ORGANIZATIONAL_UNIT_NAMES,
        key,
      )
    ) {
      throw new Error(
        `organizationalUnitNames: unknown OU key '${key}' (expected one of ` +
          `${Object.keys(DEFAULT_ORGANIZATIONAL_UNIT_NAMES).join(", ")}).`,
      );
    }
    if (
      typeof value !== "string" ||
      value.trim().length === 0 ||
      value.length > OU_NAME_MAX_LENGTH
    ) {
      throw new Error(
        `organizationalUnitNames.${key} must be a non-empty string of at most ${OU_NAME_MAX_LENGTH} characters.`,
      );
    }
    names[key as OrganizationalUnitKey] = value;
  }
  if (new Set(Object.values(names)).size !== Object.keys(names).length) {
    throw new Error(
      "organizationalUnitNames must give the five OUs distinct names; sibling OUs cannot share one.",
    );
  }
  return names;
}

export interface OrganizationConstructProps {
  /**
   * Region used to render foundation-model ARNs in SCP-01 (the platform
   * allow-list). Defaults to 'us-west-2', the reference-deployment region.
   */
  readonly primaryRegion?: string;

  /**
   * Platform Guardrail Admin role ARN. Only this role may modify Bedrock
   * Guardrails (enforced by SCP-05). Resolved to the role created in
   * Phase 3 once the platform account exists.
   */
  readonly platformGuardrailAdminRoleArn: string;

  /**
   * Whether to attach SCPs to AgenticAI-Workloads OU in addition to the
   * Sandbox OU. Default false (sandbox-first; promote only after soak).
   */
  readonly attachToWorkloadsOu?: boolean;
  /**
   * Exact 12-digit workload account IDs for SCP-09 Gateway mutation lockdown.
   * Required when promoting SCPs to Workloads; omission is sandbox-only.
   */
  readonly gatewayAdminWorkloadAccountIds?: readonly string[];
  /**
   * Approved exact role entities, controllers, execution consumers and inputs.
   * Required for member-account SCP exceptions. Protection policies attach to
   * the exact governed accounts before the business exemptions are installed.
   */
  readonly protectedAuthorityManifest?: unknown;

  /**
   * If true, the construct skips creating `CfnOrganization`, assuming the
   * Organization already exists. Use when adopting into a pre-existing
   * Organization or when deploying alongside AWS Control Tower which owns
   * the Organization resource.
   */
  readonly importExistingOrganization?: boolean;

  /**
   * When `importExistingOrganization` is true, supply the existing root ID
   * (e.g. 'r-xxxx'). Used as the parent for the OUs we create.
   */
  readonly existingRootId?: string;

  /**
   * Names for the five OUs, keyed by OU; defaults to
   * `DEFAULT_ORGANIZATIONAL_UNIT_NAMES`. AWS Organizations rejects two sibling
   * OUs with one name, so override a key when the root already holds an OU of
   * the default name (AWS Control Tower's `Security` OU, for example) instead
   * of renaming or deleting the existing OU.
   */
  readonly organizationalUnitNames?: Partial<
    Record<OrganizationalUnitKey, string>
  >;

  /**
   * Approved Bedrock Guardrail identifiers (ids or ARNs) passed into SCP-02's
   * positive allow-list check. Wire from Phase 3's GuardrailStack outputs.
   * If omitted, SCP-02 falls back to the Null-only gate (present but empty
   * GuardrailIdentifier values can bypass) and emits a synth-time warning.
   */
  readonly approvedGuardrailIds?: readonly string[];

  /**
   * Exact AgentCore / Bedrock interface VPC endpoint ids. SCP-03 / SCP-04 are
   * emitted only when these are supplied: they are VPC-mode controls, and
   * attaching them to an OU whose workloads use public AgentCore/Bedrock
   * endpoints denies those workloads' own calls.
   */
  readonly approvedAgentCoreVpceIds?: readonly string[];
  readonly approvedBedrockVpceIds?: readonly string[];

  /**
   * Emit SCP-13 (CloudWatch Omni telemetry lockdown, ADR-15). Opt-in: it
   * spends one of the nine SCP slots a target can hold. Default false.
   */
  readonly enableOmniTelemetryLockdown?: boolean;
  /** Removed SCP-13 name option; supplying it is rejected. */
  readonly omniPipelineRoleNamePatterns?: readonly string[];
  /** Removed SCP-13 name option; enroll exact telemetry identities instead. */
  readonly omniBreakGlassRoleNames?: readonly string[];

  /**
   * Exact 12-digit ids of the member accounts that several tenants share.
   * SCP-14 (the tenant-tag guard) is attached directly to each of them and to
   * nothing else. Omitted or empty: no SCP-14. Same as calling
   * `attachTenantTagGuard` after construction. Read the preconditions in
   * `scps/scp-14-tenant-tag-guard.ts` before naming an account.
   */
  readonly tenantTagGuardAccountIds?: readonly string[];
  /**
   * Whether SCP-14 carries its three principal tag statements (a tenant
   * principal cannot name itself, or a role or user it creates, as another
   * tenant). Default true. Switch them off only while a tenant's deployment
   * creates roles that do not carry its tenant tag; see
   * `TenantTagGuardOptions`.
   */
  readonly tenantTagGuardProtectPrincipalTag?: boolean;
}

/** How SCP-14 is attached. The tag key is not an option here: the portal reads `tenant-id`. */
export interface TenantTagGuardOptions {
  /**
   * Emit the three principal tag statements. Default true. Without them a
   * tenant principal that may tag or create a role can name itself another
   * tenant and then pass the resource tag statements, and the Agent Factory
   * Portal reports the account's guard as not found, because it looks for
   * every statement.
   */
  readonly protectPrincipalTenantTag?: boolean;
}

export class OrganizationConstruct extends Construct {
  readonly organization?: CfnOrganization;
  readonly ous: Record<string, CfnOrganizationalUnit>;
  readonly scps: ReadonlyMap<string, CfnPolicy>;
  readonly authorityPolicies: ReadonlyMap<string, CfnPolicy>;
  /** How many SCPs this construct attaches directly to each account. */
  private readonly directAccountPolicies = new Map<string, number>();
  private guardPolicy?: CfnPolicy;

  /** SCP-14, when the tenant-tag guard is attached. It is not in `scps`: those are the OU policies. */
  get tenantTagGuard(): CfnPolicy | undefined {
    return this.guardPolicy;
  }

  constructor(scope: Construct, id: string, props: OrganizationConstructProps) {
    super(scope, id);

    const primaryRegion = props.primaryRegion ?? "us-west-2";
    const gatewayAdminWorkloadAccountIds =
      props.gatewayAdminWorkloadAccountIds ?? [];
    if (
      !Array.isArray(gatewayAdminWorkloadAccountIds) ||
      gatewayAdminWorkloadAccountIds.some(
        (account) =>
          typeof account !== "string" || !/^[0-9]{12}$/.test(account),
      )
    ) {
      throw new Error(
        "gatewayAdminWorkloadAccountIds must contain exact 12-digit AWS account IDs.",
      );
    }
    if (
      props.attachToWorkloadsOu !== undefined &&
      typeof props.attachToWorkloadsOu !== "boolean"
    ) {
      throw new Error("attachToWorkloadsOu must be a boolean.");
    }
    if (
      props.attachToWorkloadsOu &&
      gatewayAdminWorkloadAccountIds.length === 0
    ) {
      throw new Error(
        "Promoting SCPs to Workloads requires gatewayAdminWorkloadAccountIds so SCP-09 Gateway mutation lockdown is attached.",
      );
    }
    const manifest =
      props.protectedAuthorityManifest === undefined
        ? undefined
        : validateProtectedAuthorityManifest(props.protectedAuthorityManifest);
    if (manifest) {
      const managementAccount = Stack.of(this).account;
      if (
        Token.isUnresolved(managementAccount) ||
        managementAccount !== manifest.managementAccountId
      ) {
        throw new Error(
          "protectedAuthorityManifest.managementAccountId must equal the resolved management stack account.",
        );
      }
    }

    // ------ Organization ------
    let rootId: string;
    if (props.importExistingOrganization) {
      if (!props.existingRootId) {
        throw new Error(
          "existingRootId is required when importExistingOrganization is true.",
        );
      }
      rootId = props.existingRootId;
    } else {
      this.organization = new CfnOrganization(this, "Organization", {
        featureSet: "ALL",
      });
      // CfnOrganization.RootId attribute gives us the root id for downstream OUs.
      rootId = this.organization.attrRootId;
    }

    // ------ OU hierarchy (spec §2.1.2) ------
    const ouNames = resolveOrganizationalUnitNames(
      props.organizationalUnitNames,
    );
    this.ous = {
      security: new CfnOrganizationalUnit(this, "SecurityOu", {
        name: ouNames.security,
        parentId: rootId,
      }),
      sharedServices: new CfnOrganizationalUnit(this, "SharedServicesOu", {
        name: ouNames.sharedServices,
        parentId: rootId,
      }),
      agenticaiPlatform: new CfnOrganizationalUnit(
        this,
        "AgenticAiPlatformOu",
        {
          name: ouNames.agenticaiPlatform,
          parentId: rootId,
        },
      ),
      agenticaiWorkloads: new CfnOrganizationalUnit(
        this,
        "AgenticAiWorkloadsOu",
        {
          name: ouNames.agenticaiWorkloads,
          parentId: rootId,
        },
      ),
      sandbox: new CfnOrganizationalUnit(this, "SandboxOu", {
        name: ouNames.sandbox,
        parentId: rootId,
      }),
    };

    // ------ SCPs 01-08 ------
    const scpDefinitions: readonly ScpDefinition[] = buildScpSet({
      allowedModelArns: allowedModelArns(primaryRegion),
      approvedRegions: PLATFORM_APPROVED_REGIONS,
      platformGuardrailAdminRoleArn: props.platformGuardrailAdminRoleArn,
      approvedGuardrailIds: props.approvedGuardrailIds,
      approvedAgentCoreVpceIds: props.approvedAgentCoreVpceIds,
      approvedBedrockVpceIds: props.approvedBedrockVpceIds,
      gatewayAdminWorkloadAccountIds,
      protectedAuthorityManifest: manifest,
      enableOmniTelemetryLockdown: props.enableOmniTelemetryLockdown,
      omniPipelineRoleNamePatterns: props.omniPipelineRoleNamePatterns,
      omniBreakGlassRoleNames: props.omniBreakGlassRoleNames,
    });

    const authorityPolicies = new Map<string, CfnPolicy>();
    if (manifest) {
      for (const protection of buildProtectedAuthorityPolicies(manifest)) {
        this.validateScpBodySize(protection);
        authorityPolicies.set(
          protection.id,
          new CfnPolicy(this, `ProtectedAuthority${protection.id}`, {
            content: protection.body,
            name: protection.name,
            description: protection.description,
            type: "SERVICE_CONTROL_POLICY",
            targetIds: [protection.accountId],
          }),
        );
        this.countDirectAccountPolicy(protection.accountId);
      }
    }
    this.authorityPolicies = authorityPolicies;
    const scpMap = new Map<string, CfnPolicy>();

    // Target OUs. Sandbox is always attached. Workloads gate on flag.
    const targetIds: string[] = [this.ous.sandbox.attrId];
    if (props.attachToWorkloadsOu) {
      targetIds.push(this.ous.agenticaiWorkloads.attrId);
    }

    for (const scp of scpDefinitions) {
      this.validateScpBodySize(scp);

      const cfnPolicy = new CfnPolicy(
        this,
        `Scp${scp.id.replace(/^scp-/, "")}`,
        {
          content: scp.body,
          description: scp.description,
          name: scp.name,
          type: "SERVICE_CONTROL_POLICY",
          targetIds: [...targetIds],
        },
      );
      for (const protection of authorityPolicies.values()) {
        cfnPolicy.addResourceDependency(protection);
      }

      scpMap.set(scp.id, cfnPolicy);
    }

    this.scps = scpMap;

    // AWS Organizations allows at most 10 SCPs directly attached per target,
    // including the mandatory FullAWSAccess policy. Fail synth instead of
    // failing the deployment.
    if (this.scps.size > SCP_MAX_ATTACHED_PER_TARGET - 1) {
      throw new Error(
        `OrganizationConstruct would attach ${this.scps.size} SCPs per target; AWS Organizations allows ` +
          `${SCP_MAX_ATTACHED_PER_TARGET - 1} plus FullAWSAccess.`,
      );
    }

    // Safety reminder if Workloads attachment is still opt-out.
    if (!props.attachToWorkloadsOu) {
      Annotations.of(this).addInfo(
        "SCPs attached to Sandbox OU only. Promote to AgenticAI-Workloads after the canonical soak tests pass (bash scripts/scp-sandbox-soak.sh).",
      );
    }

    // ------ SCP-14, the tenant-tag guard (opt-in, named accounts only) ------
    if (props.tenantTagGuardAccountIds !== undefined) {
      const accounts = resolveTenantTagGuardAccountIds(
        props.tenantTagGuardAccountIds,
      );
      if (accounts.length > 0) {
        this.attachTenantTagGuard(accounts, {
          protectPrincipalTenantTag: props.tenantTagGuardProtectPrincipalTag,
        });
      }
    }
  }

  /**
   * Attach SCP-14 (the tenant-tag guard) directly to the named member
   * accounts, and to nothing else. Call it once, with every account.
   *
   * It is never attached to an OU: in an account with one tenant no principal
   * carries a tenant tag, and nobody there could change the tenant tag that a
   * Runtime or Tool Gateway carries.
   *
   * Refused at synth: an id that is not 12 digits, an empty list, the
   * management account (an SCP does not bind its principals, so the account
   * would look guarded and not be), a second call, and an account that would
   * then hold more SCPs from this construct than AWS Organizations allows
   * beside FullAWSAccess. SCPs that something else attaches to the account
   * are not known here and count against the same quota.
   */
  attachTenantTagGuard(
    accountIds: readonly string[],
    options: TenantTagGuardOptions = {},
  ): CfnPolicy {
    if (this.guardPolicy) {
      throw new Error(
        "The tenant-tag guard (SCP-14) is already attached. Name every account in one call.",
      );
    }
    const accounts = resolveTenantTagGuardAccountIds(accountIds);
    if (accounts.length === 0) {
      throw new Error(
        "attachTenantTagGuard needs at least one account id. Leave it out to deploy without the tenant-tag guard.",
      );
    }
    const managementAccount = Stack.of(this).account;
    if (
      !Token.isUnresolved(managementAccount) &&
      accounts.includes(managementAccount)
    ) {
      throw new Error(
        `tenantTagGuardAccountIds names the management account ${managementAccount}. A service control policy does not bind the management account's principals, so the tenant-tag guard would have no effect there. Name member accounts only.`,
      );
    }
    const guard = scp14TenantTagGuard({
      protectPrincipalTenantTag: options.protectPrincipalTenantTag,
    });
    this.validateScpBodySize(guard);
    for (const account of accounts) this.countDirectAccountPolicy(account);
    this.guardPolicy = new CfnPolicy(
      this,
      `Scp${guard.id.replace(/^scp-/, "")}`,
      {
        content: guard.body,
        description: guard.description,
        name: guard.name,
        type: "SERVICE_CONTROL_POLICY",
        targetIds: accounts,
      },
    );
    Annotations.of(this).addInfo(
      `${guard.name} is attached directly to ${accounts.length} account(s) and to no OU. ${TENANT_TAG_GUARD_EFFECT}` +
        ((options.protectPrincipalTenantTag ?? true)
          ? ""
          : " Its principal tag statements are switched off: a tenant principal that may tag or create a role can name itself another tenant, and the Agent Factory Portal reports the guard as not found."),
    );
    return this.guardPolicy;
  }

  /**
   * One more SCP attached directly to `accountId`. AWS Organizations allows
   * at most 10 per account including FullAWSAccess; fail synth instead of
   * failing the deployment.
   */
  private countDirectAccountPolicy(accountId: string): void {
    const attached = (this.directAccountPolicies.get(accountId) ?? 0) + 1;
    if (attached > SCP_MAX_ATTACHED_PER_TARGET - 1) {
      throw new Error(
        `OrganizationConstruct would attach ${attached} SCPs directly to account ${accountId}; AWS Organizations allows ` +
          `${SCP_MAX_ATTACHED_PER_TARGET - 1} plus FullAWSAccess.`,
      );
    }
    this.directAccountPolicies.set(accountId, attached);
  }

  /** Enforce spec §2.2.11 L995 / R-SCP-017 at synth time. */
  private validateScpBodySize(scp: ScpDefinition): void {
    const len = scp.bodyJson.length;
    if (len > SCP_BODY_HARD_LIMIT) {
      throw new Error(
        `${scp.name} is ${len} chars — exceeds AWS hard limit of ${SCP_BODY_HARD_LIMIT} (R-SCP-017). Split the policy.`,
      );
    }
    if (len > SCP_BODY_SOFT_LIMIT) {
      Annotations.of(this).addWarning(
        `${scp.name} is ${len} chars — exceeds soft limit of ${SCP_BODY_SOFT_LIMIT}. Consider refactoring before the allow-list grows further.`,
      );
    }
  }
}
