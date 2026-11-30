// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import type { CatalogTool, FleetCell, McpServer } from '../api/client';
import { toEnforcementMode } from '../components/governance/cedarPosture';
import { gatewayRead, gatewayReference } from '../components/governance/gatewayView';
import {
  DECIDE_ROLES,
  PROPOSAL_EFFECT_NOTE,
  PROPOSE_ROLES,
  actingTenants,
  mayDecide,
  type ProposalCaller,
  type ProposalKind,
  type ProposalStart,
} from '../components/governance/proposalAccess';
import { totalRows, verdictView, type TotalRow, type VerdictView } from '../components/governance/promotionView';
import type { OnboardingRepository } from '../config/runtimeConfig';
import { pullRequestUrl } from '../onboarding/intake';
import { reasonError, refusalRule, rolesPhrase, shortSha256 } from './decisionRules';
import { PATTERNS } from './governanceSchema';
import type { ChangeDescriptor, Proposal, ProposalChange, ProposalCheck, ProposalInput } from './proposalsClient';
import type { ActionFailure, AuditEvent } from './registrationsClient';

/**
 * Pure view rules for change proposals: wording, the form's checks, which decision a caller is
 * offered, and the file an approved proposal yields. The proposal functions of the API enforce
 * every rule themselves; these decide what is offered and check a form the way the API will.
 */

// --- Kind, status and what a proposal changes ------------------------------------------------

const KIND_LABEL: Record<ProposalKind, string> = { policy_mode: 'Policy mode', tool_subscription: 'Tool subscriptions' };

/** Narrows a kind. A word this page does not know is null, and is then shown as recorded. */
export function proposalKind(raw: string | null | undefined): ProposalKind | null {
  const word = (raw ?? '').trim().toLowerCase();
  return word === 'policy_mode' || word === 'tool_subscription' ? word : null;
}

export function kindLabel(raw: string | null | undefined): string {
  const kind = proposalKind(raw);
  return kind ? KIND_LABEL[kind] : (raw ?? '').trim() || 'Not known';
}

export type ProposalState = 'proposed' | 'approved' | 'rejected' | 'withdrawn';

/**
 * Narrows a status to one of the four the API sends. Anything else is null: not a state this
 * page acts on, and never read as an approval.
 */
export function proposalState(raw: string | null | undefined): ProposalState | null {
  const word = (raw ?? '').trim().toLowerCase();
  return word === 'proposed' || word === 'approved' || word === 'rejected' || word === 'withdrawn' ? word : null;
}

const STATE_VIEW: Record<ProposalState, { label: string; cls: string }> = {
  proposed: { label: 'Waiting for a decision', cls: 'bg-amber-50 text-amber-800' },
  approved: { label: 'Approved', cls: 'bg-emerald-50 text-emerald-800' },
  rejected: { label: 'Rejected', cls: 'bg-red-50 text-red-800' },
  withdrawn: { label: 'Withdrawn', cls: 'bg-slate-200 text-slate-800' },
};

/** The statuses the list can be narrowed to. The narrowing is done in the browser, on `proposalState`. */
export const STATE_OPTIONS: { value: ProposalState; label: string }[] = (Object.keys(STATE_VIEW) as ProposalState[]).map((value) => ({
  value,
  label: STATE_VIEW[value].label,
}));

/** A status this page does not know is shown as recorded, never as approved. */
export function statusView(raw: string | null | undefined): { label: string; cls: string } {
  const state = proposalState(raw);
  return state ? STATE_VIEW[state] : { label: (raw ?? '').trim() || 'Not known', cls: 'bg-slate-100 text-slate-700' };
}

export type PolicyModeWord = 'LOG_ONLY' | 'ENFORCE';

/** The two modes a proposal can name, as the pipeline's context value spells them. */
export function modeWord(raw: string | null | undefined): PolicyModeWord | null {
  const word = (raw ?? '').trim().toUpperCase();
  return word === 'LOG_ONLY' || word === 'ENFORCE' ? word : null;
}

export type Direction = 'promote' | 'demote';

export const DIRECTIONS: Record<Direction, { from: PolicyModeWord; to: PolicyModeWord; label: string; effect: string }> = {
  promote: {
    from: 'LOG_ONLY',
    to: 'ENFORCE',
    label: 'Enforce the policies (LOG_ONLY to ENFORCE)',
    effect: 'Once it has taken effect, a tool call that no policy permits is blocked on the Tool Gateways of the Workstream.',
  },
  demote: {
    from: 'ENFORCE',
    to: 'LOG_ONLY',
    label: 'Return to logging only (ENFORCE to LOG_ONLY)',
    effect: 'Once it has taken effect, each decision is logged and nothing is blocked on the Tool Gateways of the Workstream.',
  },
};

/** Which of the two changes of mode a proposal names, or null when it names neither. */
export function directionOf(change: ProposalChange | null | undefined): Direction | null {
  const from = modeWord(change?.from);
  const to = modeWord(change?.to);
  if (from === 'LOG_ONLY' && to === 'ENFORCE') return 'promote';
  if (from === 'ENFORCE' && to === 'LOG_ONLY') return 'demote';
  return null;
}

function ids(raw: unknown): string[] {
  return Array.isArray(raw) ? raw.filter((id): id is string => typeof id === 'string' && id.trim() !== '').map((id) => id.trim()) : [];
}

/** The tool ids a proposal adds and removes. A missing or malformed list is empty. */
export function toolChanges(change: ProposalChange | null | undefined): { add: string[]; remove: string[] } {
  return { add: ids(change?.add), remove: ids(change?.remove) };
}

/** What a proposal changes, in one line. Never more than the proposal says. */
export function changeSummary(proposal: Pick<Proposal, 'kind' | 'change'>): string {
  const kind = proposalKind(proposal.kind);
  if (kind === 'policy_mode') {
    const word = (raw: string | null | undefined) => modeWord(raw) ?? ((raw ?? '').trim() || 'not said');
    return `Policy mode: ${word(proposal.change?.from)} to ${word(proposal.change?.to)}`;
  }
  if (kind === 'tool_subscription') {
    const { add, remove } = toolChanges(proposal.change);
    const parts = [add.length > 0 ? `add ${add.join(', ')}` : '', remove.length > 0 ? `remove ${remove.join(', ')}` : ''].filter(Boolean);
    return parts.length > 0 ? `Tool subscriptions: ${parts.join('; ')}` : 'Tool subscriptions: no tool named';
  }
  return `${kindLabel(proposal.kind)}: a change this page cannot describe`;
}

/** The Workstream a proposal is for, as `tenant/agent`. */
export function workstreamLabel(proposal: Pick<Proposal, 'tenant_id' | 'agent_id'>): string {
  const tenant = (proposal.tenant_id ?? '').trim();
  const agent = (proposal.agent_id ?? '').trim();
  return tenant && agent ? `${tenant}/${agent}` : tenant || agent || 'Not said';
}

// --- What a descriptor is, said wherever one is offered or shown ------------------------------

const UNTIL_MERGED = 'when the descriptor is merged in the repository and the Workload pipeline has run with the new value';
const APPLIED_BY = 'not from a file in the repository, so the person who operates the pipeline applies the merged descriptor there';

/** What an approved proposal of each kind is, and where the pipeline takes the value from today. */
export const EFFECT_NOTE: Record<ProposalKind, string> = {
  policy_mode: `Approving this proposal changes nothing that is deployed. It yields a change descriptor, and the policy mode changes only ${UNTIL_MERGED}. Today that pipeline takes the mode from the context value agenticai/gatewayPolicyEngineMode it was deployed with, ${APPLIED_BY}.`,
  tool_subscription: `Approving this proposal changes nothing that is deployed. It yields a change descriptor, and the tool subscriptions change only ${UNTIL_MERGED}. Today that pipeline takes the subscribed tools from the context value agenticai/gaRegistryExpectedToolIds it was deployed with, ${APPLIED_BY}.`,
};

/** The note for a proposal: its kind's own, or the one for both kinds when the kind is not known. */
export function effectNote(kind: string | null | undefined): string {
  const known = proposalKind(kind);
  return known ? EFFECT_NOTE[known] : PROPOSAL_EFFECT_NOTE;
}

/** Said above the list and above the form. */
export const PROPOSALS_SUBTITLE =
  'Changes proposed to a Workstream’s policy mode or tool subscriptions. One person proposes, a second person decides, and an approved proposal yields a change descriptor to merge.';

// --- Who proposes and who decides -------------------------------------------------------------

export const WHO_PROPOSES = `A change of the policy mode is proposed by ${rolesPhrase(PROPOSE_ROLES.policy_mode)}, a change of tool subscriptions by ${rolesPhrase(PROPOSE_ROLES.tool_subscription)}. The proposer must hold the tenant of the Workstream.`;

export const WHO_DECIDES = `A proposal is decided by a second person: whoever made it cannot approve or reject it. A change of the policy mode is decided by ${rolesPhrase(DECIDE_ROLES.policy_mode)}, a change of tool subscriptions by ${rolesPhrase(DECIDE_ROLES.tool_subscription)}. The decider must hold the tenant of the Workstream.`;

export const OWN_PROPOSAL_NOTE = 'You made this proposal, so you cannot approve or reject it. A second person must decide.';
export const OTHER_TENANT_PROPOSAL_NOTE = 'This proposal is for a tenant you do not act for, so you cannot decide it.';

export const DECIDE_KIND_NOTE: Record<ProposalKind, string> = {
  policy_mode: `A change of the policy mode is decided by ${rolesPhrase(DECIDE_ROLES.policy_mode)}, which is not your role.`,
  tool_subscription: `A change of tool subscriptions is decided by ${rolesPhrase(DECIDE_ROLES.tool_subscription)}, which is not your role.`,
};

// The tenants the caller acts for are read where the two entry links are decided, outside this folder.
export { actingTenants };

export interface OfferedProposalActions {
  /** Approve and Reject are offered. */
  decide: boolean;
  /** Withdraw is offered: the caller made the proposal, and it still waits. */
  withdraw: boolean;
  /** Why a decision the caller's authority would allow is not offered on this proposal. */
  note: string | null;
}

/**
 * Which actions are offered on a proposal that waits. A decision belongs to a second person,
 * and a withdrawal to the proposer: the two are never offered to the same caller. This only
 * decides what is shown: the API enforces every rule again, and its refusal is displayed if a
 * request is made anyway.
 */
export function offeredProposalActions(
  proposal: Pick<Proposal, 'status' | 'kind' | 'tenant_id' | 'proposed_by_me'>,
  user: ProposalCaller | null | undefined,
): OfferedProposalActions {
  const none: OfferedProposalActions = { decide: false, withdraw: false, note: null };
  if (proposalState(proposal.status) !== 'proposed') return none;
  // The two-person rule: only the boolean `true` marks the caller as the proposer.
  const own = proposal.proposed_by_me === true;
  const withdraw = own && user?.can_propose === true;
  if (user?.can_decide_proposals !== true) return { ...none, withdraw };
  const kind = proposalKind(proposal.kind);
  if (own) return { ...none, withdraw, note: OWN_PROPOSAL_NOTE };
  if (kind && !mayDecide(user, kind)) return { ...none, note: DECIDE_KIND_NOTE[kind] };
  const tenants = actingTenants(user);
  if (tenants !== null && !tenants.includes((proposal.tenant_id ?? '').trim())) return { ...none, note: OTHER_TENANT_PROPOSAL_NOTE };
  return { decide: true, withdraw: false, note: null };
}

/** Said with Withdraw: what it does, and that it cannot be taken back. */
export const WITHDRAW_NOTE =
  'Withdrawing takes this proposal back before anyone decides it. Nothing is changed by it, and a withdrawn proposal cannot be decided or reopened: propose the change again if it is still wanted.';

// --- The Workstreams a proposal can be made for -----------------------------------------------

export interface Workstream {
  tenantId: string;
  agentId: string;
  /** The `Agent.id` of each agent the cells of the Workstream link to. */
  agentRefs: string[];
  environments: string[];
}

export function workstreamKey(workstream: Pick<Workstream, 'tenantId' | 'agentId'>): string {
  return `${workstream.tenantId}/${workstream.agentId}`;
}

/**
 * The Workstreams of the cells the caller is shown, each once, sorted. A Workstream is a tenant
 * and an agent id of the cell configuration; its cells are its environments.
 */
export function workstreamsOf(cells: readonly Pick<FleetCell, 'tenant_id' | 'agent_id' | 'agent_ref' | 'environment'>[] | null | undefined): Workstream[] {
  const found = new Map<string, Workstream>();
  for (const cell of cells ?? []) {
    const tenantId = (cell.tenant_id ?? '').trim();
    const agentId = (cell.agent_id ?? '').trim();
    if (!tenantId || !agentId) continue;
    const key = `${tenantId}/${agentId}`;
    const entry = found.get(key) ?? { tenantId, agentId, agentRefs: [], environments: [] };
    if (cell.agent_ref && !entry.agentRefs.includes(cell.agent_ref)) entry.agentRefs.push(cell.agent_ref);
    if (cell.environment && !entry.environments.includes(cell.environment)) entry.environments.push(cell.environment);
    found.set(key, entry);
  }
  return [...found.values()].sort((a, b) => workstreamKey(a).localeCompare(workstreamKey(b)));
}

/**
 * The Workstreams the caller can propose a change for: those of the tenants the caller acts
 * for. A caller can be shown the cells of more tenants than that (the security role reads the
 * fleet), and the API answers a proposal for any other tenant as for a Workstream that does
 * not exist. Not narrowed for a caller who acts for every tenant, or whose profile does not say.
 */
export function proposableWorkstreams(list: readonly Workstream[], user: { registration_tenants?: unknown } | null | undefined): Workstream[] {
  const tenants = actingTenants(user);
  return tenants === null ? [...list] : list.filter((w) => tenants.includes(w.tenantId));
}

/**
 * The Workstream the form starts with, from where the person came from:
 *
 * - from an agent: the Workstream whose cells link to that agent, and no other. An agent no
 *   cell links to singles out none, also when its tenant has one Workstream: that one is
 *   another agent's;
 * - from a Tool Gateway that names its Workstream (`agent_id`): that Workstream, and no other;
 * - else the only Workstream of the tenant they came from, or the only one there is.
 *
 * Empty when none of these singles one out: the person then chooses.
 */
export function initialWorkstream(list: readonly Workstream[], start: ProposalStart = {}, gateways?: readonly McpServer[] | null): string {
  const agentRef = (start.agentRef ?? '').trim();
  if (agentRef) {
    const byAgent = list.filter((w) => w.agentRefs.includes(agentRef));
    return byAgent.length === 1 ? workstreamKey(byAgent[0]) : '';
  }
  const tenant = (start.tenantId ?? '').trim();
  const gatewayId = (start.gatewayId ?? '').trim();
  const gateway = gatewayId ? (gateways ?? []).find((g) => g.id === gatewayId) : undefined;
  const named = typeof gateway?.agent_id === 'string' ? gateway.agent_id.trim() : '';
  if (gateway && named) {
    const byGateway = list.filter((w) => w.tenantId === (gateway.tenant_id ?? '').trim() && w.agentId === named);
    return byGateway.length === 1 ? workstreamKey(byGateway[0]) : '';
  }
  const byTenant = tenant ? list.filter((w) => w.tenantId === tenant) : [];
  if (byTenant.length === 1) return workstreamKey(byTenant[0]);
  return !tenant && list.length === 1 ? workstreamKey(list[0]) : '';
}

/** Said on the form opened from an agent that none of the listed Workstreams' cells link to. */
export const AGENT_WITHOUT_WORKSTREAM_NOTE =
  'The agent you came from is linked to no Workstream cell you can propose a change for, so no Workstream is chosen here. A change is proposed for a Workstream, not for a single agent.';

/** What the form says about where the person came from, or null when there is nothing to say. */
export function startNote(list: readonly Workstream[], start: ProposalStart = {}): string | null {
  const agentRef = (start.agentRef ?? '').trim();
  return agentRef && !list.some((w) => w.agentRefs.includes(agentRef)) ? AGENT_WITHOUT_WORKSTREAM_NOTE : null;
}

// --- The Tool Gateways and the tools the form shows -------------------------------------------

export interface TenantGateway {
  id: string;
  name: string;
  /** `log_only`, `enforce` or `none`; null when the mode is not known. */
  mode: 'none' | 'log_only' | 'enforce' | null;
  environment: string;
}

/** The Tool Gateways of one tenant that a reader read. A reference and a gateway no reader read say nothing of the tenant's mode or tools. */
function readGatewaysOf(gateways: readonly McpServer[] | null | undefined, tenantId: string | null | undefined): McpServer[] {
  const tenant = (tenantId ?? '').trim();
  if (!tenant) return [];
  return (gateways ?? []).filter((g) => g.kind === 'gateway' && g.tenant_id === tenant && !gatewayReference(g) && gatewayRead(g));
}

const asTenantGateway = (g: McpServer): TenantGateway => ({ id: g.id, name: g.name || g.id, mode: toEnforcementMode(g.cedar_enforcement_mode), environment: (g.environment ?? '').trim() });
const byGatewayName = (a: TenantGateway, b: TenantGateway) => a.name.localeCompare(b.name) || a.id.localeCompare(b.id);

/**
 * The Tool Gateways of one tenant that a reader read, whichever Workstream of the tenant each
 * is of. A reference (a gateway of another tenant) and a gateway no reader read are left out:
 * neither says anything about this tenant's mode.
 */
export function tenantGateways(gateways: readonly McpServer[] | null | undefined, tenantId: string): TenantGateway[] {
  return readGatewaysOf(gateways, tenantId).map(asTenantGateway).sort(byGatewayName);
}

/**
 * Whose gateways a list is: `workstream` when the API says which Workstream each gateway is of
 * (`agent_id`), so the list is the one the API applies its rules to; `tenant` when it does not
 * say, and the list is every gateway of the tenant.
 */
export type GatewayScope = 'workstream' | 'tenant';

/**
 * The gateways of a Workstream as the API takes them when it checks a proposal: those whose
 * own tags name the tenant and the agent id of the Workstream. A gateway whose tags name no
 * Workstream (`agent_id` null) is nobody's and is not looked at. Only against an API that
 * does not send `agent_id` at all is the tenant all there is to go by.
 */
function serversOf(gateways: readonly McpServer[] | null | undefined, workstream: Pick<Workstream, 'tenantId' | 'agentId'> | null | undefined): { scope: GatewayScope; servers: McpServer[] } {
  const ofTenant = readGatewaysOf(gateways, workstream?.tenantId);
  if (ofTenant.length > 0 && ofTenant.every((g) => g.agent_id === undefined)) return { scope: 'tenant', servers: ofTenant };
  const agentId = (workstream?.agentId ?? '').trim();
  return { scope: 'workstream', servers: ofTenant.filter((g) => g.agent_id === undefined || (g.agent_id ?? '').trim() === agentId) };
}

export interface WorkstreamGateways {
  scope: GatewayScope;
  gateways: TenantGateway[];
}

/** The Tool Gateways a proposal for the Workstream is checked against, as far as the API says whose each gateway is. */
export function workstreamGateways(
  gateways: readonly McpServer[] | null | undefined,
  workstream: Pick<Workstream, 'tenantId' | 'agentId'> | null | undefined,
): WorkstreamGateways {
  const { scope, servers } = serversOf(gateways, workstream);
  return { scope, gateways: servers.map(asTenantGateway).sort(byGatewayName) };
}

/**
 * Said under the choice of mode when the API would refuse the mode the proposal starts from
 * (`PRO-08`): `from` must be the mode the reader reports now for every Tool Gateway of the
 * Workstream. Where the gateways are known to be the Workstream's, one gateway in another mode
 * is said, by name. Where only the tenant's gateways are known, the warning is raised only
 * when none of them is in that mode: another one may belong to another Workstream. Null when
 * nothing speaks against the proposal, when no change is chosen, and when no gateway is known.
 */
export function modeMismatch(direction: Direction | '', gateways: readonly TenantGateway[], scope: GatewayScope = 'tenant'): string | null {
  if (!direction || gateways.length === 0) return null;
  const wanted = direction === 'promote' ? 'log_only' : 'enforce';
  const now = direction === 'promote' ? 'logging only' : 'enforcing';
  const others = gateways.filter((g) => g.mode !== wanted);
  if (others.length === 0) return null;
  if (scope === 'tenant') {
    return others.length < gateways.length
      ? null
      : `No Tool Gateway of this tenant is read as ${now} now. The proposal is refused unless that is the mode the reader reports for the Workstream.`;
  }
  const refused = 'The proposal is refused unless that is the mode the reader reports for every Tool Gateway of the Workstream.';
  if (others.length === gateways.length) return `No Tool Gateway of this Workstream is read as ${now} now. ${refused}`;
  const named = others.map((g) => `${g.name}${g.environment ? ` (${g.environment})` : ''}`);
  return `Not every Tool Gateway of this Workstream is read as ${now} now: ${named.join(', ')} ${named.length === 1 ? 'is' : 'are'} not. ${refused}`;
}

export interface ToolChoice {
  toolId: string;
  name: string;
}

const byToolId = (a: ToolChoice, b: ToolChoice) => a.toolId.localeCompare(b.toolId);

/** The tools that can be added: the approved records of the tools catalog. */
export function approvedTools(catalog: readonly CatalogTool[] | null | undefined): ToolChoice[] {
  return (catalog ?? [])
    .filter((tool) => (tool.status ?? '').trim().toUpperCase() === 'APPROVED' && (tool.tool_id ?? '').trim() !== '')
    .map((tool) => ({ toolId: tool.tool_id.trim(), name: tool.name || tool.tool_id }))
    .sort(byToolId);
}

/**
 * The tools that can be removed: the catalog tools the Tool Gateways of the Workstream serve
 * now. The API refuses to remove a tool no gateway of the Workstream serves (`PRO-04`), so a
 * tool of another Workstream of the same tenant is not offered where the API says whose a
 * gateway is.
 */
export function servedTools(gateways: readonly McpServer[] | null | undefined, workstream: Pick<Workstream, 'tenantId' | 'agentId'> | null | undefined): ToolChoice[] {
  const found = new Map<string, ToolChoice>();
  for (const gateway of serversOf(gateways, workstream).servers) {
    for (const tool of gateway.available_tools ?? []) {
      const toolId = (tool.tool_id ?? '').trim();
      if (toolId && !found.has(toolId)) found.set(toolId, { toolId, name: tool.name || toolId });
    }
  }
  return [...found.values()].sort(byToolId);
}

// --- The form ---------------------------------------------------------------------------------

export interface ProposalDraft {
  kind: ProposalKind | '';
  /** The chosen Workstream as `tenant/agent`, or empty. */
  workstream: string;
  direction: Direction | '';
  add: string[];
  remove: string[];
  reason: string;
  acknowledgeDenies: boolean;
}

export const EMPTY_PROPOSAL: ProposalDraft = { kind: '', workstream: '', direction: '', add: [], remove: [], reason: '', acknowledgeDenies: false };

export type ProposalField = 'kind' | 'workstream' | 'direction' | 'tools' | 'reason';
export type ProposalErrors = Partial<Record<ProposalField, string>>;

/** The draft after another kind was chosen: what was chosen for the kind before is let go. */
export function withKind(draft: ProposalDraft, kind: ProposalKind): ProposalDraft {
  return { ...draft, kind, direction: '', add: [], remove: [], acknowledgeDenies: false };
}

/**
 * The draft after another Workstream was chosen. Two things belonged to the Workstream before
 * and are let go: the tools chosen to remove (its gateways serve them), and the
 * acknowledgement (it was of the promotion check of its gateways, not of the ones shown now).
 */
export function withWorkstream(draft: ProposalDraft, workstream: string): ProposalDraft {
  return { ...draft, workstream, remove: [], acknowledgeDenies: false };
}

/** The draft after another change of mode was chosen: an acknowledgement goes with a promotion that was looked at. */
export function withDirection(draft: ProposalDraft, direction: Direction): ProposalDraft {
  return { ...draft, direction, acknowledgeDenies: false };
}

/** The tenant and the agent id of a `tenant/agent` key, or null when it is not one. */
export function workstreamOf(key: string): { tenantId: string; agentId: string } | null {
  const [tenantId, agentId, ...rest] = key.split('/');
  return tenantId && agentId && rest.length === 0 ? { tenantId, agentId } : null;
}

const unique = (list: readonly string[]) => [...new Set(list.map((id) => id.trim()).filter(Boolean))].sort();

/** Checks the form the way the API will. An empty result means valid. */
export function validateProposal(draft: ProposalDraft): ProposalErrors {
  const errors: ProposalErrors = {};
  if (!draft.kind) errors.kind = 'Choose what to change.';
  if (!workstreamOf(draft.workstream)) errors.workstream = 'Choose the Workstream the change is for.';
  if (draft.kind === 'policy_mode' && !draft.direction) errors.direction = 'Choose the change of mode.';
  if (draft.kind === 'tool_subscription') {
    const add = unique(draft.add);
    const remove = unique(draft.remove);
    const both = add.filter((id) => remove.includes(id));
    const pattern = new RegExp(PATTERNS.toolId);
    if (add.length + remove.length === 0) errors.tools = 'Choose at least one tool to add or to remove.';
    else if ([...add, ...remove].some((id) => !pattern.test(id))) errors.tools = 'One of the tool ids is not a valid tool id.';
    else if (both.length > 0) errors.tools = `A tool cannot be added and removed in one proposal: ${both.join(', ')}.`;
  }
  const reason = reasonError(draft.reason);
  if (reason) errors.reason = reason;
  return errors;
}

/**
 * The request body of a draft, or null for a draft `validateProposal` does not accept: nothing
 * is built from a form that is not complete, so no change is ever sent that was not chosen.
 * Only the fields of the chosen kind are sent, and the acknowledgement only for a promotion
 * that carries it.
 */
export function proposalInput(draft: ProposalDraft): ProposalInput | null {
  const workstream = workstreamOf(draft.workstream);
  if (!workstream || !draft.kind || Object.keys(validateProposal(draft)).length > 0) return null;
  const base = { tenant_id: workstream.tenantId, agent_id: workstream.agentId, kind: draft.kind, reason: draft.reason.trim() };
  if (draft.kind === 'policy_mode') {
    if (!draft.direction) return null;
    const { from, to } = DIRECTIONS[draft.direction];
    return { ...base, change: { from, to }, ...(draft.direction === 'promote' && draft.acknowledgeDenies ? { acknowledge_denies: true } : {}) };
  }
  return { ...base, change: { add: unique(draft.add), remove: unique(draft.remove) } };
}

/** Ties the API's validation errors to the fields of the form. Never throws. */
export function proposalServerErrors(detail: unknown): ProposalErrors & { other: string[] } {
  const out: ProposalErrors & { other: string[] } = { other: [] };
  if (!Array.isArray(detail)) return out;
  for (const item of detail) {
    if (typeof item !== 'object' || item === null) continue;
    const { loc, msg } = item as { loc?: unknown; msg?: unknown };
    if (typeof msg !== 'string' || !msg) continue;
    const path = Array.isArray(loc) ? loc.map(String) : [];
    if (path.includes('reason')) out.reason ??= msg;
    else if (path.includes('add') || path.includes('remove')) out.tools ??= msg;
    else if (path.includes('from') || path.includes('to')) out.direction ??= msg;
    else if (path.includes('tenant_id') || path.includes('agent_id')) out.workstream ??= msg;
    else if (path.includes('kind')) out.kind ??= msg;
    else out.other.push(msg);
  }
  return out;
}

export const ACKNOWLEDGE_LABEL =
  'I have read the promotion check. Where it reports calls that would have been denied, I propose the change all the same.';
export const ACKNOWLEDGE_HINT =
  'Needed only when the check of a Tool Gateway of the Workstream reports calls that would have been denied: without it the proposal is then refused. A check that finds no traffic, or that cannot be read, is refused either way. The API runs the check itself when the proposal is made and again when it is decided. It records the acknowledgement only with a check that counted such calls: ticked beside a check that counted none, it acknowledges nothing.';

/** Said under a refusal that asks for the acknowledgement by the name of its API field: which control of the form that is. */
export const ACKNOWLEDGE_REMEDY =
  'To propose the change all the same, tick the statement under the promotion check that begins “I have read the promotion check”, and send the proposal again.';

/**
 * A refusal of a promotion for want of the acknowledgement, with the way to give it. The API
 * names its field (`acknowledge_denies`), which the form shows as a checkbox. Any other
 * refusal, and one the API gave advice for itself, is returned as it is.
 */
export function withAcknowledgeRemedy(failure: ActionFailure): ActionFailure {
  const asksForIt = refusalRule(failure.message) === 'PRO-05' && failure.message.includes('acknowledge_denies');
  return asksForIt && !failure.hint ? { ...failure, hint: ACKNOWLEDGE_REMEDY } : failure;
}

export const NOT_OFFERED_MODES_NOTE =
  'Only the change between logging and enforcing can be proposed. Attaching a policy engine, or removing one, needs the role names of each account and stays with the people who operate the pipeline.';

// --- The promotion check stored with a proposal -----------------------------------------------

/** The check of one Tool Gateway of the Workstream, inside the check of a proposal. */
export interface CheckGatewayRow {
  key: string;
  /** The gateway's name, else its id. */
  name: string;
  environment: string;
  verdict: VerdictView;
  totals: TotalRow[];
  warnings: string[];
}

export interface CheckView {
  verdict: VerdictView;
  totals: TotalRow[];
  acknowledged: boolean;
  reference: string | null;
  /** Which Tool Gateway each verdict is about. Empty when the API names none. */
  gateways: CheckGatewayRow[];
}

export const ACKNOWLEDGED_NOTE = 'The proposer acknowledged the calls that would have been denied.';

/** The headings of the two checks a promotion can hold: the one it was made on, and the one it was approved on. */
export const CHECK_HEADING = {
  made: 'Promotion check when the proposal was made',
  approved: 'Promotion check when the proposal was approved',
} as const;

/** The check the API stored with a promotion, worded like the check on the gateway's page. Null when it stored none. */
export function checkView(check: ProposalCheck | null | undefined): CheckView | null {
  if (!check || typeof check !== 'object') return null;
  const gateways = Array.isArray(check.gateways) ? check.gateways.filter((row) => typeof row === 'object' && row !== null) : [];
  return {
    verdict: verdictView(check.verdict),
    totals: totalRows(check.totals),
    acknowledged: check.acknowledged === true,
    reference: shortSha256(check.check_sha256),
    gateways: gateways.map((row, index) => {
      const id = (row.gateway_id ?? '').trim();
      return {
        key: `${id}/${index}`,
        name: (row.gateway_name ?? '').trim() || id || 'A Tool Gateway',
        environment: (row.environment ?? '').trim(),
        verdict: verdictView(row.verdict),
        totals: totalRows(row.totals),
        warnings: Array.isArray(row.warnings) ? row.warnings.filter((note): note is string => typeof note === 'string' && note.trim() !== '') : [],
      };
    }),
  };
}

/**
 * The withdrawal of a proposal: why and when its proposer took it back. Null for a proposal
 * that was not withdrawn. A reason or a time the API did not send is empty or null, never made up.
 */
export function withdrawalView(proposal: Pick<Proposal, 'status' | 'withdrawn_at' | 'withdrawal_reason'>): { reason: string; at: string | null } | null {
  if (proposalState(proposal.status) !== 'withdrawn') return null;
  return { reason: (proposal.withdrawal_reason ?? '').trim(), at: (proposal.withdrawn_at ?? '').trim() || null };
}

// --- The change descriptor of an approved proposal --------------------------------------------

/** A relative path of plain segments: nothing that could leave the repository's tree. */
const SAFE_PATH = /^[A-Za-z0-9._-]+(\/[A-Za-z0-9._-]+)*$/;
export const MAX_DESCRIPTOR_PATH = 240;

function isSafePath(raw: unknown): raw is string {
  if (typeof raw !== 'string') return false;
  const path = raw.trim();
  return path !== '' && path.length <= MAX_DESCRIPTOR_PATH && SAFE_PATH.test(path) && !path.split('/').some((part) => part === '.' || part === '..');
}

const segment = (raw: string | null | undefined, fallback: string) => (raw ?? '').trim().replace(/[^A-Za-z0-9._-]+/g, '-').replace(/^[-.]+|[-.]+$/g, '') || fallback;

/** Where a descriptor goes when the API names no path: `changes/<tenant>/<agent>/<proposal id>.json`. */
export function defaultDescriptorPath(proposal: Pick<Proposal, 'proposal_id' | 'tenant_id' | 'agent_id'>): string {
  return `changes/${segment(proposal.tenant_id, 'tenant')}/${segment(proposal.agent_id, 'agent')}/${segment(proposal.proposal_id, 'proposal')}.json`;
}

export interface DescriptorFile {
  /** The file content: the descriptor as the API sent it, as indented JSON with a final newline. */
  json: string;
  /** Where the descriptor goes in the repository. */
  path: string;
  /** The name of the downloaded file. */
  filename: string;
  /** The first twelve characters of the API's hash of the descriptor, for two people to compare. */
  reference: string | null;
}

/**
 * The file an approved proposal yields, or null when the API sent no descriptor. The content
 * is the API's document, unchanged: the page adds nothing to it and leaves nothing out.
 */
export function descriptorFile(
  proposal: Pick<Proposal, 'proposal_id' | 'tenant_id' | 'agent_id'>,
  descriptor: ChangeDescriptor | null | undefined,
): DescriptorFile | null {
  if (typeof descriptor !== 'object' || descriptor === null || Array.isArray(descriptor) || Object.keys(descriptor).length === 0) return null;
  const path = isSafePath(descriptor.path) ? descriptor.path.trim() : defaultDescriptorPath(proposal);
  return {
    json: `${JSON.stringify(descriptor, null, 2)}\n`,
    path,
    filename: path.split('/').pop() || 'change-descriptor.json',
    reference: shortSha256(descriptor.sha256),
  };
}

export type DescriptorLinkGap = 'no_repository' | 'too_long';

/**
 * The address of the repository host's new-file page with the path and the descriptor filled
 * in, which the person opens signed in as themselves. Without a repository, or when the
 * address would be too long, there is none, and `gap` says which.
 */
export function descriptorLink(
  repository: OnboardingRepository | null | undefined,
  file: Pick<DescriptorFile, 'path' | 'json'>,
): { url: string; gap: null } | { url: null; gap: DescriptorLinkGap } {
  if (!repository) return { url: null, gap: 'no_repository' };
  const url = pullRequestUrl(repository, file.path, file.json);
  return url ? { url, gap: null } : { url: null, gap: 'too_long' };
}

export const DESCRIPTOR_LINK_NOTE: Record<DescriptorLinkGap, string> = {
  no_repository:
    'This deployment names no repository, so no pre-filled link is offered. Download the descriptor and open a pull request with it in the repository your Platform team names.',
  too_long: 'The descriptor is too long for a pre-filled link. Download it and add it to the repository by hand, at the path shown.',
};

/** Said with the link: what it opens, and that the portal itself opens nothing. */
export const DESCRIPTOR_LINK_HINT =
  'The link opens the repository’s own new-file page with the path and the descriptor filled in. You are signed in there as yourself: commit the file to a new branch and open the pull request. The portal holds no repository credential and opens no pull request. If the page opens empty, download the descriptor and add it by hand.';

/** What the page says when there is no link. Null when there is one. */
export function descriptorLinkNote(gap: DescriptorLinkGap | null, repositoryProblems?: readonly string[] | null): string | null {
  if (!gap) return null;
  const problems = (repositoryProblems ?? []).map((problem) => problem.trim()).filter(Boolean);
  if (gap === 'no_repository' && problems.length > 0) {
    return `This deployment names a repository, but its configuration cannot be used, so no pre-filled link is offered. ${problems.join(' ')} Download the descriptor and open a pull request with it in the repository your Platform team names.`;
  }
  return DESCRIPTOR_LINK_NOTE[gap];
}

/** Said with the descriptor itself. Where the pipeline takes the value from is said once, at the top of the page. */
export const DESCRIPTOR_IS_NOTE =
  'This file is the approved change, for a pull request. It deploys nothing: the change takes effect only when the file is merged and the Workload pipeline has run with the new value.';

/** Said in place of a descriptor on an approved proposal for which the API sent none. */
export const NO_DESCRIPTOR_NOTE = 'This proposal is approved, but the API sent no change descriptor for it, so there is nothing to download here.';

// --- History ----------------------------------------------------------------------------------

const ACTION_LABEL: Record<string, string> = { propose: 'Propose', create: 'Propose', approve: 'Approve', reject: 'Reject', withdraw: 'Withdraw' };

/**
 * The action of a history entry, in words. The audit trail names the approval of a proposal
 * `proposal_approve` (the release approval reads it under that name), so a word is read with
 * or without that prefix. A word this page does not know is shown as recorded.
 */
export function proposalActionLabel(action: string): string {
  const word = action.replace(/^proposal_/, '');
  return Object.prototype.hasOwnProperty.call(ACTION_LABEL, word) ? ACTION_LABEL[word] : action;
}

export interface ProposalHistoryRow {
  key: string;
  at: string;
  actor: string;
  role: string;
  action: string;
  /** `allowed`, `denied`, `failed`, or `incomplete` for an intent with no result. */
  outcome: string;
  reason: string;
}

/**
 * One row per action, as for a registration: the result is the row, and an intent whose result
 * never arrived is kept and marked, because an action that may have happened without a
 * recorded result is worth seeing.
 */
export function proposalHistoryRows(events: readonly AuditEvent[] | null | undefined): ProposalHistoryRow[] {
  const list = events ?? [];
  const answered = (e: AuditEvent) => `${e.request_id}\u0000${e.action}`;
  const withResult = new Set(list.filter((e) => e.phase === 'result').map(answered));
  return list
    .filter((e) => e.phase === 'result' || !withResult.has(answered(e)))
    .map((e) => ({
      key: e.event_id,
      at: e.at,
      actor: e.actor_label ?? '',
      role: e.actor_role ?? '',
      action: e.action,
      outcome: e.phase === 'result' ? e.outcome : 'incomplete',
      reason: e.reason ?? '',
    }));
}

// --- What a decision made true -----------------------------------------------------------------

/**
 * The status the page shows after a decision made on it. The API's answer to the decision
 * stands while the proposal, read again, still says that it waits: that read can be older
 * than the decision, and would offer the decision a second time. Any other status of the
 * proposal is the API's later word and wins.
 */
export function settledStatus(read: string | null | undefined, answered: string | null | undefined): string {
  const after = proposalState(answered);
  if (proposalState(read) === 'proposed' && after !== null && after !== 'proposed') return after;
  return read ?? '';
}

/** What to say after a decision or a withdrawal, from the API's answer. It claims an approval only when the answer says so. */
export function decisionMessage(decision: 'approve' | 'reject' | 'withdraw', status: string | null | undefined): string {
  const state = proposalState(status);
  if (decision === 'approve' && state === 'approved') return 'The proposal is approved. Its change descriptor is below: nothing is changed until it is merged and the pipeline has run.';
  if (decision === 'reject' && state === 'rejected') return 'The proposal is rejected. Nothing was changed.';
  if (decision === 'withdraw' && state === 'withdrawn') return 'The proposal is withdrawn. Nothing was changed.';
  const said = (status ?? '').trim();
  return said ? `The request was sent. The API answered with the status ${said}.` : 'The request was sent. The API did not say what the proposal’s status is now.';
}
