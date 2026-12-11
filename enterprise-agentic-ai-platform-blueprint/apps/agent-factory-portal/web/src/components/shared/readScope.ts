// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0

/**
 * Pure rules for the read scope: what the API says the caller is shown, and how the pages word
 * it. The API narrows every read to the tenants a product team holds; this module only says so.
 * It never narrows anything itself and never hides what the API sent.
 *
 * An API that does not scope reads sends no `read_scope`. Nothing is then said about scope, and
 * every page reads as it did before.
 */

/** What an answer covers, as far as it says. */
export type ScopeView =
  | { mode: 'fleet' }
  /** `tenants` is null when the API says the answer is scoped and the list it sent cannot be read. */
  | { mode: 'tenants'; tenants: string[] | null };

interface ScopeHolder {
  read_scope?: unknown;
}

interface TenantName {
  id: string;
  name?: string | null;
}

/**
 * Reads a `read_scope` value. Only the words `fleet` and `tenants` are understood; anything
 * else, a missing value included, is null: not said.
 */
export function readScopeOf(raw: unknown): ScopeView | null {
  if (typeof raw !== 'object' || raw === null) return null;
  const { mode, tenants } = raw as { mode?: unknown; tenants?: unknown };
  const word = typeof mode === 'string' ? mode.trim().toLowerCase() : '';
  if (word === 'fleet') return { mode: 'fleet' };
  if (word !== 'tenants') return null;
  if (!Array.isArray(tenants)) return { mode: 'tenants', tenants: null };
  const ids = tenants.filter((t): t is string => typeof t === 'string' && t.trim() !== '').map((t) => t.trim());
  return { mode: 'tenants', tenants: [...new Set(ids)] };
}

/** True when the holder (the profile, or an aggregate document) says it is scoped to tenants. */
export function isScoped(holder: ScopeHolder | null | undefined): boolean {
  return readScopeOf(holder?.read_scope)?.mode === 'tenants';
}

/**
 * Whether a document is scoped. The document's own word wins, because it describes that answer;
 * when it says nothing, the profile's word stands in. Neither saying anything is not scoped.
 */
export function documentScoped(document: ScopeHolder | null | undefined, user: ScopeHolder | null | undefined): boolean {
  const own = readScopeOf(document?.read_scope);
  return own ? own.mode === 'tenants' : isScoped(user);
}

/**
 * Whether a download is scoped, from its `X-Portal-Read-Scope` header. The header describes
 * that file, so it wins; when it is absent or not readable, the profile's word stands in.
 */
export function downloadScoped(header: string | null | undefined, user: ScopeHolder | null | undefined): boolean {
  const word = (header ?? '').trim().toLowerCase();
  if (word === 'tenants') return true;
  if (word === 'fleet') return false;
  return isScoped(user);
}

/** A tenant as the notice names it: its name with the id after it when the two differ, else the id. */
function tenantLabel(id: string, names: readonly TenantName[] | null | undefined): string {
  const name = (names?.find((t) => t.id === id)?.name ?? '').trim();
  return name && name !== id ? `${name} (${id})` : id;
}

export const NO_TENANT_NOTICE =
  'No tenant is assigned to your groups, so nothing is listed. Ask the platform team to add your group to the tenant map.';

export const SCOPED_UNNAMED_NOTICE =
  'You are shown only the agents, Tool Gateways and registrations of the tenants your groups hold. Totals count only these.';

export interface ScopeNoticeView {
  text: string;
  /** True when the caller holds no tenant, so every list is empty. */
  empty: boolean;
}

/**
 * The notice shown once above every page to a caller whose reads are scoped, or null when the
 * caller reads the fleet or the API does not say. It names the tenants, so that an empty list
 * or a small total is read as "of these tenants" and never as "of the organization".
 */
export function scopeNotice(
  user: (ScopeHolder & { tenants?: readonly TenantName[] | null }) | null | undefined,
): ScopeNoticeView | null {
  const scope = readScopeOf(user?.read_scope);
  if (!scope || scope.mode !== 'tenants') return null;
  if (scope.tenants === null) return { text: SCOPED_UNNAMED_NOTICE, empty: false };
  if (scope.tenants.length === 0) return { text: NO_TENANT_NOTICE, empty: true };
  const named = scope.tenants.map((id) => tenantLabel(id, user?.tenants)).join(', ');
  return { text: `You are shown the agents, Tool Gateways and registrations of: ${named}. Totals count only these.`, empty: false };
}

/** The heading of the totals on the fleet page for a scoped caller. */
export const SCOPED_TOTALS_HEADING = 'Your tenants';

/**
 * Sentences that say "every" or "the fleet" for a fleet reader, and their scoped twins. A page
 * picks one with `scoped`; the fleet wording is the one the page had before reads were scoped.
 */
export const SCOPE_WORDING = {
  fleetSubtitle: {
    fleet: 'Every agent the factory knows about, registered or only detected, and what needs attention first. Cells change only through their pipeline.',
    tenants: 'The agents of your tenants, registered or only detected, and what needs attention first. Cells change only through their pipeline.',
  },
  inventoryHeading: { fleet: 'Inventory', tenants: SCOPED_TOTALS_HEADING },
  healthHeading: { fleet: 'Fleet health', tenants: 'Health of your tenants’ cells' },
  noCells: { fleet: 'No Workstream cells are reporting yet.', tenants: 'No Workstream cell of your tenants is reporting yet.' },
  observedIntro: {
    fleet: 'The agents CloudWatch Omni observes in telemetry',
    tenants: 'The agents of your tenants that CloudWatch Omni observes in telemetry',
  },
  agentsSubtitle: {
    fleet: 'One inventory of every agent, registered or only detected running. Agents are created and changed through their descriptor and pipeline, not from this portal.',
    tenants: 'The agents of your tenants, registered or only detected running. Agents are created and changed through their descriptor and pipeline, not from this portal.',
  },
  noAgents: { fleet: 'No agents in the inventory yet.', tenants: 'No agent of your tenants is in the inventory yet.' },
  gatewaysSubtitle: {
    fleet: 'The gateways agents call tools through. Each is governed once, with its own tools, Cedar policies and subscribed agents. The default gateway authorises callers with AWS IAM.',
    tenants:
      'The gateways of your tenants, and the ones your agents subscribe to. Each is governed once, with its own tools, Cedar policies and subscribed agents. The default gateway authorises callers with AWS IAM.',
  },
  noGateways: { fleet: 'No tool gateway was read or detected.', tenants: 'No tool gateway of your tenants was read or detected.' },
  observabilitySubtitle: {
    fleet: 'Traces, cost and token usage across the fleet for a date range. Telemetry is collected by each Workstream cell and aggregated centrally for reading only.',
    tenants:
      'Traces, cost and token usage of your tenants’ agents for a date range. Telemetry is collected by each Workstream cell and aggregated centrally for reading only.',
  },
  noRegistrations: { fleet: 'No registrations yet.', tenants: 'No registration of your tenants yet.' },
  graphScope: { fleet: '', tenants: 'Only the agents of your tenants are drawn, with the principals and tool gateways they connect to.' },
  postureIntro: {
    fleet: 'Which security services the portal could read in each account it reads agents in.',
    tenants: 'Which security services the portal could read in the accounts of your tenants’ cells.',
  },
} as const;

export type ScopeWordingKey = keyof typeof SCOPE_WORDING;

/** The sentence for a place on a page: the scoped twin for a scoped view, else the fleet wording. */
export function scopeWording(key: ScopeWordingKey, scoped: boolean): string {
  return SCOPE_WORDING[key][scoped ? 'tenants' : 'fleet'];
}

/** How the agents list counts its rows. A scoped caller is told what the total is a total of. */
export function agentsShownLine(shown: number, total: number, scoped: boolean): string {
  return scoped ? `${shown} of ${total} agents of your tenants shown` : `${shown} of ${total} agents shown`;
}

export const SCOPED_EXPORT_NOTE = 'It holds only the agents of your tenants.';

/** What the export control says after saving. A scoped file says what it holds. */
export function exportSavedMessage(filename: string, scoped: boolean): string {
  return scoped ? `Saved ${filename}. ${SCOPED_EXPORT_NOTE}` : `Saved ${filename}.`;
}
