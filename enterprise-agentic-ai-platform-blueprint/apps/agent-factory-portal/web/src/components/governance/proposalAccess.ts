// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0

/**
 * Who is offered the change proposals, and the address of the form that makes one.
 *
 * Kept outside the actions folder: the menu and two read pages only need to know whether to
 * draw a link, and must not download the feature's code for that. Nothing here grants
 * anything. The proposal functions of the API decide who may propose and who may decide, and
 * a refusal of theirs is shown. These rules only keep a link that would lead to a refusal off
 * the page.
 */

/** The two things a proposal can change. */
export type ProposalKind = 'tool_subscription' | 'policy_mode';

export const PROPOSAL_KINDS: readonly ProposalKind[] = ['policy_mode', 'tool_subscription'];

/**
 * The roles that may propose each kind of change, and the roles that may decide it. They must
 * be the API's own lists; they are read only to narrow what the API's two words
 * (`can_propose`, `can_decide_proposals`) allow, never to widen it.
 */
export const PROPOSE_ROLES: Record<ProposalKind, readonly string[]> = {
  policy_mode: ['platform', 'security'],
  tool_subscription: ['developer', 'platform'],
};
export const DECIDE_ROLES: Record<ProposalKind, readonly string[]> = {
  policy_mode: ['platform', 'security'],
  tool_subscription: ['approver', 'platform', 'security'],
};

/** Every role one of the four lists names: a role that is not among them is not narrowed. */
const KNOWN_ROLES: ReadonlySet<string> = new Set([...Object.values(PROPOSE_ROLES), ...Object.values(DECIDE_ROLES)].flat());

/** What the profile says of the caller, as far as proposals go. */
export interface ProposalCaller {
  can_propose?: unknown;
  can_decide_proposals?: unknown;
  portal_role?: unknown;
  /** The tenants the caller acts for: `["*"]` for every tenant, null when the profile does not say. */
  registration_tenants?: unknown;
}

function roleOf(user: ProposalCaller | null | undefined): string | null {
  const role = typeof user?.portal_role === 'string' ? user.portal_role.trim() : '';
  return role === '' ? null : role;
}

/**
 * Whether one of the lists lets the caller's role through. A profile that names no portal
 * role, or a role none of the lists knows, is not narrowed: the API's word then stands alone.
 */
function roleAllows(user: ProposalCaller | null | undefined, roles: readonly string[]): boolean {
  const role = roleOf(user);
  return role === null || !KNOWN_ROLES.has(role) || roles.includes(role);
}

/**
 * Whether the caller may propose a change: of the kind given, or of any kind when none is.
 * Only the boolean `true` of the profile counts.
 */
export function mayPropose(user: ProposalCaller | null | undefined, kind?: ProposalKind): boolean {
  if (user?.can_propose !== true) return false;
  return kind ? roleAllows(user, PROPOSE_ROLES[kind]) : PROPOSAL_KINDS.some((k) => roleAllows(user, PROPOSE_ROLES[k]));
}

/** Whether the caller may decide a proposal another person made: of the kind given, or of any kind. */
export function mayDecide(user: ProposalCaller | null | undefined, kind?: ProposalKind): boolean {
  if (user?.can_decide_proposals !== true) return false;
  return kind ? roleAllows(user, DECIDE_ROLES[kind]) : PROPOSAL_KINDS.some((k) => roleAllows(user, DECIDE_ROLES[k]));
}

/**
 * The tenants the caller acts for, from `/users/me`: null means every tenant, or not known.
 *
 * A caller can read more than they act for: the security role reads the whole fleet and acts
 * for the tenants its groups are mapped to. A proposal for a Workstream of any other tenant is
 * answered 404 by the API, as for a Workstream that does not exist.
 */
export function actingTenants(user: { registration_tenants?: unknown } | null | undefined): string[] | null {
  const raw = user?.registration_tenants;
  const list = Array.isArray(raw) ? raw.filter((t): t is string => typeof t === 'string') : null;
  return list === null || list.includes('*') ? null : list;
}

/**
 * Whether the caller acts for a tenant, as far as the profile says. True for a caller who acts
 * for every tenant, and where the profile does not say: only what can be judged is narrowed.
 * A tenant that is not named is no tenant the caller acts for.
 */
export function actsForTenant(user: { registration_tenants?: unknown } | null | undefined, tenantId: string | null | undefined): boolean {
  const tenants = actingTenants(user);
  return tenants === null || tenants.includes((tenantId ?? '').trim());
}

/** The kinds the caller may propose, in the order the form lists them. */
export function proposableKinds(user: ProposalCaller | null | undefined): ProposalKind[] {
  return PROPOSAL_KINDS.filter((kind) => mayPropose(user, kind));
}

interface ProposalFeatures {
  governedActions?: unknown;
  changeProposals?: unknown;
}

/** True when the deployment takes change proposals: both switches are the boolean `true`. */
export function proposalsEnabled(features: ProposalFeatures | null | undefined): boolean {
  return features?.governedActions === true && features?.changeProposals === true;
}

/** Whether the menu lists the Proposals page: the deployment takes proposals, and the caller may make or decide one. */
export function offersProposals(features: ProposalFeatures | null | undefined, user: ProposalCaller | null | undefined): boolean {
  return proposalsEnabled(features) && (mayPropose(user) || mayDecide(user));
}

/**
 * Whether a page offers the caller the way to propose a change of one kind for what it shows:
 * a gateway or an agent of the tenant given. Not for a tenant the caller does not act for:
 * the API would answer the proposal as for a Workstream that does not exist.
 */
export function offersProposal(
  features: ProposalFeatures | null | undefined,
  user: ProposalCaller | null | undefined,
  kind: ProposalKind,
  tenantId: string | null | undefined,
): boolean {
  return proposalsEnabled(features) && mayPropose(user, kind) && actsForTenant(user, tenantId);
}

/** What the form is opened with: where the person came from. Each part is optional. */
export interface ProposalStart {
  /** The tenant of the gateway or of the agent the person came from. */
  tenantId?: string | null;
  /** `Agent.id` of the agent the person came from, to choose its Workstream. */
  agentRef?: string | null;
  /** The id of the tool gateway the person came from, whose promotion check is then shown first. */
  gatewayId?: string | null;
}

export const PROPOSALS_PATH = '/proposals';

/** The address of the form for a new proposal, with what is known of where the person came from. */
export function proposalFormPath(kind: ProposalKind, start: ProposalStart = {}): string {
  const query = new URLSearchParams({ kind });
  const set = (name: string, value: string | null | undefined) => {
    const text = (value ?? '').trim();
    if (text) query.set(name, text);
  };
  set('tenant', start.tenantId);
  set('agent', start.agentRef);
  set('gateway', start.gatewayId);
  return `${PROPOSALS_PATH}/new?${query.toString()}`;
}

/**
 * Said wherever a proposal is offered or shown: what an approved proposal is, and what it is
 * not. The two context keys are where the Workload pipeline takes the two values from today.
 */
export const PROPOSAL_EFFECT_NOTE =
  'A proposal changes nothing that is deployed. Once a second person approves it, it is a change descriptor: a file. The change takes effect only when the descriptor is merged in the repository and the Workload pipeline has run with the new value. Today that pipeline takes the policy mode and the subscribed tools from the context values it was deployed with (agenticai/gatewayPolicyEngineMode and agenticai/gaRegistryExpectedToolIds), not from a file in the repository, so the person who operates the pipeline applies a merged descriptor there.';

/** The same, in one sentence, beside a link that leads to the form. */
export const PROPOSAL_ENTRY_NOTE =
  'A proposal is decided by a second person and then yields a change descriptor. It takes effect only when the descriptor is merged and the Workload pipeline has run with the new value.';
