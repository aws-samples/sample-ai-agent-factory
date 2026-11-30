/*
 * Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
 * SPDX-License-Identifier: MIT-0
 */

/** Platform environments the portal can be deployed for. */
export type PortalEnvironment = "nonprod" | "prod";

/** Identity providers the portal can sign users in with. */
export type PortalIdentityProvider = "cognito" | "entra";

/**
 * Portal personas, from the blueprint operating model (README section 1.3).
 * The API maps identity-provider groups onto these roles; the web application
 * only displays them.
 */
export const PORTAL_ROLES = [
  "platform",
  "security",
  "sre",
  "finops",
  "approver",
  "developer",
  "readonly",
] as const;
export type PortalRole = (typeof PORTAL_ROLES)[number];

/** Amazon Cognito groups created for the personas, and the role each maps to. */
export const PORTAL_COGNITO_GROUPS: Readonly<Record<string, PortalRole>> = {
  "platform-engineering": "platform",
  "security-and-risk": "security",
  "platform-sre": "sre",
  finops: "finops",
  "human-approvers": "approver",
  "product-teams": "developer",
  "portal-readonly": "readonly",
};

/**
 * What a signed-in person reads.
 *
 *   tenant  the central personas (platform, security, sre, finops) read the
 *           fleet; every other role reads only the tenants its groups hold in
 *           the tenant map. The default.
 *   fleet   every mapped role reads the whole fleet.
 */
export const PORTAL_READ_SCOPES = ["tenant", "fleet"] as const;
export type PortalReadScope = (typeof PORTAL_READ_SCOPES)[number];

export function isPortalReadScope(value: unknown): value is PortalReadScope {
  return (PORTAL_READ_SCOPES as readonly unknown[]).includes(value);
}

/** Response header in which the read API says how the answer was scoped. Lower case, as CORS lists it. */
export const PORTAL_READ_SCOPE_HEADER = "x-portal-read-scope";

export function isPortalEnvironment(value: unknown): value is PortalEnvironment {
  return value === "nonprod" || value === "prod";
}

export function portalStackName(environment: PortalEnvironment): string {
  return `AgenticAI-AgentFactoryPortal-${environment}`;
}

export function portalEdgeStackName(environment: PortalEnvironment): string {
  return `AgenticAI-AgentFactoryPortal-Edge-${environment}`;
}

export function portalFleetReaderStackName(environment: PortalEnvironment): string {
  return `AgenticAI-AgentFactoryPortal-FleetReader-${environment}`;
}

/** Execution role of the portal API function (Platform account). */
export function portalApiRoleName(environment: PortalEnvironment): string {
  return `AgenticAI-PortalApi-${environment}`;
}

/** Read-only role the portal API assumes in a Workstream cell account. */
export function portalFleetReaderRoleName(environment: PortalEnvironment): string {
  return `AgenticAI-PortalFleetReader-${environment}`;
}

export function portalApiRoleArn(
  partition: string,
  platformAccountId: string,
  environment: PortalEnvironment,
): string {
  return `arn:${partition}:iam::${platformAccountId}:role/${portalApiRoleName(environment)}`;
}

/** SSM parameters the Platform Registry stack already publishes. */
export function registrySsmParameter(
  environment: PortalEnvironment,
  leaf: "id" | "arn",
): string {
  return `/agenticai/registry/v1/${environment}/${leaf}`;
}

/** Role of the portal's containment function (Platform account). */
export function portalContainmentRoleName(environment: PortalEnvironment): string {
  return `AgenticAI-PortalContainment-${environment}`;
}

/** Role the containment function assumes in a Workstream cell account. */
export function portalContainmentTargetRoleName(environment: PortalEnvironment): string {
  return `AgenticAI-PortalContainmentTarget-${environment}`;
}

/**
 * Role of the portal's containment sweeper function (Platform account). The
 * sweeper stops sessions in the background; it has a role of its own so that
 * IAM, not its code, keeps it from changing a Runtime's resource policy.
 *
 * The name starts with the containment role's name and a hyphen on purpose:
 * the scoped CloudFormation execution policy of the portal stage already
 * covers `role/AgenticAI-PortalContainment-*`, so adding this role needs no
 * change to that policy and no second bootstrap. The trust policies that name
 * the containment role compare the whole ARN, so the shared prefix widens
 * nothing.
 */
export function portalSweeperRoleName(environment: PortalEnvironment): string {
  return `AgenticAI-PortalContainment-Sweeper-${environment}`;
}

/**
 * Role the sweeper function assumes in a Workstream cell account. Named to
 * fall under `role/AgenticAI-PortalContainmentTarget-*` of the cell's scoped
 * execution policy, for the same reason as {@link portalSweeperRoleName}.
 */
export function portalSweepTargetRoleName(environment: PortalEnvironment): string {
  return `AgenticAI-PortalContainmentTarget-Sweep-${environment}`;
}

/** Read-only role for an external governance or inventory tool. */
export function portalExternalReaderRoleName(environment: PortalEnvironment): string {
  return `AgenticAI-ExternalInventoryReader-${environment}`;
}

/**
 * Role of the portal's release approval function (Platform account, opt-in).
 * The only role of the portal that can answer a manual approval of a Workload
 * pipeline, and it can answer only the production approvals of the pipelines
 * the cells name.
 *
 * The name falls under none of the role patterns of the `portal` execution
 * document, which has no room for another. The second document,
 * `portal-extension`, names this role and the two below
 * (`pipelines/bootstrap/render-cfn-execution-policy.py`).
 */
export function portalReleaseApproverRoleName(environment: PortalEnvironment): string {
  return `AgenticAI-PortalReleaseApprover-${environment}`;
}

/**
 * Role of the function with which a person proposes a change to what a
 * Workstream's pipeline deploys, or withdraws their own proposal (Platform
 * account, opt-in). It cannot record a decision on a proposal.
 */
export function portalProposerRoleName(environment: PortalEnvironment): string {
  return `AgenticAI-PortalProposer-${environment}`;
}

/**
 * Role of the function with which a second person approves or rejects a
 * proposed change (Platform account, opt-in). It cannot record a proposal.
 */
export function portalChangeApproverRoleName(environment: PortalEnvironment): string {
  return `AgenticAI-PortalChangeApprover-${environment}`;
}

/**
 * Role of the portal's cost collector function (Platform account). The
 * collector is the only part of the portal that asks AWS Cost Explorer and
 * AWS Budgets for anything: it runs on a schedule, assumes the cost reader
 * role of each cell that granted one, and writes what it read to the snapshot
 * table. No request to the portal runs it.
 *
 * The name starts with the first 25 characters of the portal stack's name on
 * purpose: the scoped CloudFormation execution policy of the portal stage
 * already covers `role/AgenticAI-AgentFactoryPor*` (the pattern of the roles
 * CloudFormation names after the stack), so adding this role needs no change
 * to a role pattern. The trust policies that name this role compare the whole
 * ARN, so the shared prefix widens nothing.
 */
export function portalCostCollectorRoleName(environment: PortalEnvironment): string {
  return `AgenticAI-AgentFactoryPortalCost-${environment}`;
}

export function portalCostCollectorRoleArn(
  partition: string,
  platformAccountId: string,
  environment: PortalEnvironment,
): string {
  return `arn:${partition}:iam::${platformAccountId}:role/${portalCostCollectorRoleName(environment)}`;
}

/**
 * The schedule that runs the cost collector (an Amazon EventBridge rule of
 * the default event bus). Named, and not left to CloudFormation, so that the
 * second document of the portal's scoped execution policy can hold the rule
 * by a name pattern, and an operator can find the rule to pause it.
 */
export function portalCostScheduleName(environment: PortalEnvironment): string {
  return `AgenticAI-AgentFactoryPortalCost-${environment}`;
}

/** Billing read role the cost collector assumes in a cell account that granted it. */
export function portalCostReaderRoleName(environment: PortalEnvironment): string {
  return `AgenticAI-PortalCostReader-${environment}`;
}

/**
 * Role the cost collector assumes in the management (payer) account, to read
 * which cost allocation tags are active. Optional: a member account cannot
 * read that, so without this role the portal says the status is unknown.
 */
export function portalBillingTagReaderRoleName(environment: PortalEnvironment): string {
  return `AgenticAI-PortalBillingTagReader-${environment}`;
}

/**
 * The two cost stacks carry the portal stack's prefix, like the fleet reader
 * stack: CloudFormation names their managed policies after the stack, and the
 * scoped execution policies hold policies by that prefix.
 */
export function portalCostReaderStackName(environment: PortalEnvironment): string {
  return `AgenticAI-AgentFactoryPortal-CostReader-${environment}`;
}

export function portalBillingReaderStackName(environment: PortalEnvironment): string {
  return `AgenticAI-AgentFactoryPortal-BillingReader-${environment}`;
}
