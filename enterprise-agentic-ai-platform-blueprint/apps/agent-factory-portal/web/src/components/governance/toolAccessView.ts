// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import type { GatewayToolAccess, ToolAccess } from '../../api/client';
import { maskAccountIds } from '../shared/arnDisplay';
import { toEnforcementMode } from './cedarPosture';

/**
 * Wording for an agent's effective access per tool. The analysis covers one layer, the policy
 * engine, so the words stay narrow: a verdict that is not known is "Not known", never "Denied"
 * and never "None". Pure, so every wire state is unit tested.
 */
export interface Verdict {
  label: string;
  cls: string;
  hint: string;
}

const NEUTRAL = 'bg-slate-100 text-slate-700';

export const NOT_KNOWN: Verdict = {
  label: 'Not known',
  cls: NEUTRAL,
  hint: 'The policy engine’s decision for this tool could not be worked out. It is not known whether a call is allowed.',
};

const EFFECTIVE: Record<string, Verdict> = {
  allowed: { label: 'Allowed', cls: 'bg-emerald-50 text-emerald-800', hint: 'A policy permits the call, and the policy engine enforces.' },
  conditional: {
    label: 'Allowed for some users',
    cls: 'bg-amber-50 text-amber-900',
    hint: 'A policy permits the call only for users in the groups it names.',
  },
  allowed_unenforced: {
    label: 'Allowed, not enforced',
    cls: 'bg-amber-50 text-amber-900',
    hint: 'No policy engine enforces on this gateway, so every caller that IAM authorises can call the tool.',
  },
  denied: { label: 'Denied', cls: 'bg-rose-50 text-rose-800', hint: 'No policy permits the call, and the policy engine enforces.' },
};

/** What the policy engine does with a call today. */
export function effectiveVerdict(effective: string | null | undefined): Verdict {
  return EFFECTIVE[(effective ?? '').trim().toLowerCase()] ?? NOT_KNOWN;
}

export const WOULD_BE_NOT_KNOWN = 'Not known';

const WOULD_BE: Record<string, string> = {
  allowed: 'Would be allowed',
  conditional: 'Would be allowed for some users',
  denied: 'Would be denied',
};

/**
 * What enforcing would decide, while the engine only logs. A missing value, `unknown` and a
 * word this build does not know are all "Not known": none of them is shown as a denial.
 */
export function wouldBeText(wouldBe: string | null | undefined): string {
  return WOULD_BE[(wouldBe ?? '').trim().toLowerCase()] ?? WOULD_BE_NOT_KNOWN;
}

const POLICY: Record<string, string> = {
  permit: 'Permit',
  no_permit: 'No permit',
  conditional: 'Conditional permit',
  not_analysed: 'Not analysed',
  not_evaluated: 'Not evaluated',
};

export function policyLabel(policy: string | null | undefined): string {
  return POLICY[(policy ?? '').trim().toLowerCase()] ?? 'Not known';
}

const CATALOGUE: Record<string, string> = {
  approved: 'Approved',
  deprecated: 'Deprecated',
  not_registered: 'Not in the tools catalog',
};

/** The tool's standing in the tools catalog. Another status is shown as recorded. */
export function catalogueLabel(catalogue: string | null | undefined): string {
  const word = (catalogue ?? '').trim();
  if (!word) return 'Not known';
  return CATALOGUE[word.toLowerCase()] ?? word.replace(/_/g, ' ');
}

/** Whether the registration declares the tool. Null means there is no registration to compare with. */
export function declaredLabel(declared: boolean | null | undefined): string {
  if (declared === true) return 'Declared';
  if (declared === false) return 'Not declared';
  return 'No registration';
}

/** The policy words for which the policies were matched against a caller. */
const MATCHED = new Set(['permit', 'conditional', 'no_permit']);

/**
 * Who the permits name. Null when the policies were not matched against a caller at all (not
 * analysed, not evaluated, or a word this build does not know): nothing is then said about who.
 */
export function principalText(row: Pick<ToolAccess, 'policy' | 'principal_match' | 'groups'>): string | null {
  if (!MATCHED.has((row.policy ?? '').trim().toLowerCase())) return null;
  switch ((row.principal_match ?? '').trim().toLowerCase()) {
    case 'runtime_role':
      return 'Names the role this agent runs as';
    case 'any_oauth_user':
      return 'Names any authenticated user';
    case 'oauth_groups': {
      const groups = (row.groups ?? []).filter((g) => typeof g === 'string' && g.trim() !== '');
      return groups.length > 0 ? `Names users in ${groups.join(', ')}` : 'Names users in the groups a policy lists';
    }
    case 'none':
      return 'No permit names this agent';
    default:
      return 'Who the permit names is not known';
  }
}

const MODE_NOTE = {
  none: 'No policy engine is attached to this gateway: every caller that IAM authorises can call every tool.',
  log_only: 'The policy engine logs its decisions and blocks nothing. “If enforced” is what it would decide if it enforced.',
  enforce: 'The policy engine enforces: a call that no policy permits is blocked.',
} as const;

export const MODE_UNKNOWN_NOTE = 'The policy mode of this gateway is not known, so nothing is said about its tools.';

/** One sentence about the gateway's policy mode, above its tools. */
export function modeNote(mode: string | null | undefined): string {
  const known = toEnforcementMode(mode);
  return known ? MODE_NOTE[known] : MODE_UNKNOWN_NOTE;
}

/** True while the engine logs without enforcing, or when a tool carries a would-be verdict: the "If enforced" column is shown then. */
export function showsWouldBe(gateway: Pick<GatewayToolAccess, 'enforcement_mode' | 'tools'>): boolean {
  return toEnforcementMode(gateway.enforcement_mode) === 'log_only' || (gateway.tools ?? []).some((t) => (t.would_be ?? '').trim() !== '');
}

const LINK_SOURCE: Record<string, string> = {
  registry: 'Named by the agent’s registration.',
  runtime_env: 'Configured on the agent’s runtime.',
  tags: 'Matched by its tenant, agent and environment tags.',
};

/** How the agent is linked to the gateway, as a sentence. Null when the API did not say, or said something else. */
export function linkSourceText(source: string | null | undefined): string | null {
  return LINK_SOURCE[(source ?? '').trim().toLowerCase()] ?? null;
}

/** The gateway target that serves the tool, with its status as recorded. Null when no target is named. */
export function targetText(row: Pick<ToolAccess, 'target_name' | 'target_status'>): string | null {
  const name = (row.target_name ?? '').trim();
  if (!name) return null;
  const status = (row.target_status ?? '').trim();
  return status ? `Target ${name} (${status})` : `Target ${name}`;
}

export const TOOL_ACCESS_SCOPE_NOTE =
  'This is what the gateway’s policy engine decides for this agent, tool by tool. It is one layer, not a full IAM evaluation.';

export const RUNTIME_ROLE_UNKNOWN_NOTE =
  'The role this agent runs as could not be read, so no permit can be matched to it. Each tool that depends on it is shown as not known.';

/** Said when the API lists no layer of its own. These are never covered by this analysis. */
export const DEFAULT_NOT_EVALUATED: readonly string[] = [
  'The identity policy of the role the agent runs as',
  'The resource policy of the gateway',
  'Service control policies of the organization',
  'The resource policy of each tool’s alias',
  'The policy evaluated inside a tool’s own function',
];

/**
 * Sentences from the API, fit to show: empty ones dropped, each one once, and any account id
 * masked the way every page masks it. A reason may name a role, and a role's ARN names an account.
 */
export function shownNotes(notes: readonly (string | null | undefined)[] | null | undefined): string[] {
  const texts = (notes ?? []).filter((n): n is string => typeof n === 'string' && n.trim() !== '').map((n) => maskAccountIds(n.trim()));
  return [...new Set(texts)];
}

/** The layers the analysis leaves out: the API's list, else the default one. Never empty. */
export function notEvaluatedList(sent: readonly string[] | null | undefined): readonly string[] {
  const list = shownNotes(sent);
  return list.length > 0 ? list : DEFAULT_NOT_EVALUATED;
}

/** The reasons of a row as sentences. A reason without text shows its code, so nothing is dropped. */
export function reasonTexts(row: Pick<ToolAccess, 'reasons'>): string[] {
  return shownNotes((row.reasons ?? []).map((r) => (r?.text ?? '').trim() || (r?.code ?? '').trim()));
}
