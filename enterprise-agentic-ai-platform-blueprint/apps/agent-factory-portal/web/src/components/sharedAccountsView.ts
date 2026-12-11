// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import type { SharedAccount, TenantTagGuard } from '../api/client';
import { accountLabel } from './governance/inventory';
import { maskAccountIds } from './shared/arnDisplay';

/**
 * Pure view rules for the accounts several tenants share, and for the tenant-tag guard on them.
 *
 * In such an account the `tenant-id` tag on a Runtime decides which tenant an agent belongs
 * to. The guard is a service control policy that protects that tag. The portal reports whether
 * it found the guard and changes nothing on that account: the state is never an authority.
 * Only the word `verified` reads as verified; a state that is missing, unknown or new reads
 * as not checked.
 */
export type GuardState = 'verified' | 'not_found' | 'unknown';

/** Narrows the guard state. Anything that is neither `verified` nor `not_found` is unknown. */
export function guardState(raw: unknown): GuardState {
  const word = typeof raw === 'string' ? raw.trim().toLowerCase() : '';
  if (word === 'verified') return 'verified';
  if (word === 'not_found') return 'not_found';
  return 'unknown';
}

const GUARD_BADGE: Record<GuardState, { label: string; cls: string }> = {
  verified: { label: 'Verified', cls: 'bg-emerald-50 text-emerald-800' },
  not_found: { label: 'Not found', cls: 'bg-amber-50 text-amber-900' },
  unknown: { label: 'Not checked', cls: 'bg-white text-slate-700 border border-dashed border-slate-400' },
};

const ATTACHED_TO: Record<string, string> = {
  account: 'attached to this account',
  ou: 'attached to an organizational unit above this account',
  root: 'attached to the root of the organization',
};

/**
 * `not_found` says that the guard is not there, or that it cannot bind this account: a
 * statement is missing or was changed, the account is the management account of its
 * organization (which no service control policy binds), or the statements are attached in a
 * form that matches nothing in the account's partition. The API's sentence says which. So the
 * first sentence claims no more than all three have in common.
 *
 * What follows the API's sentence says what the state means and what the guard is. It tells
 * nobody to attach anything, for any of the three: the guard is an opt-in, and when and how it
 * is attached is for the blueprint's operator guide to say (`docs/AGENT_FACTORY_PORTAL.md`).
 * The page advises nothing that the guide does not, so it names the guide's section by its
 * title and repeats none of its steps.
 */
export const GUARD_NOT_FOUND_NOTE = 'The tenant-tag guard was not found in a form that binds this account.';
/** What the state means: what holds in a shared account that the guard does not bind. */
export const GUARD_WITHOUT_NOTE = 'Without the guard, whoever may tag a Runtime or a Tool Gateway in this account decides its tenant.';
/** The title of the operator guide's section on shared accounts, as the guide writes it. */
export const GUARD_GUIDE_SECTION = 'Accounts shared by several tenants';
/** What the guard is, and where the operator guide says when and how it is attached. It is no instruction. */
export const GUARD_OPT_IN_NOTE = `The guard is an opt-in that the organization’s administrators attach from the blueprint’s management stage. The portal’s operator guide says when and how, under “${GUARD_GUIDE_SECTION}”.`;
export const GUARD_UNKNOWN_NOTE = 'Whether the tenant-tag guard is attached to this account could not be checked.';
export const GUARD_UNKNOWN_FALLBACK = 'The API did not say why.';

function sentence(value: unknown): string {
  return typeof value === 'string' && value.trim() !== '' ? maskAccountIds(value.trim()) : '';
}

export interface GuardView {
  state: GuardState;
  label: string;
  cls: string;
  /** What the state means for this account, as sentences. Never empty. */
  lines: string[];
  checkedAt: string | null;
}

/**
 * The guard of one account. `verified` names the policy and where it is attached; `not_found`
 * gives the API's reason, then what the state means, that the guard is an opt-in and where the
 * operator guide says when and how; `unknown` says why it could not be checked. A guard the
 * API did not send at all is unknown.
 */
export function guardView(guard: TenantTagGuard | null | undefined): GuardView {
  const state = guardState(guard?.state);
  const detail = sentence(guard?.detail);
  const lines: string[] = [];
  if (state === 'verified') {
    const policy = sentence(guard?.policy_name);
    const attached = typeof guard?.attached_to === 'string' ? guard.attached_to.trim().toLowerCase() : '';
    const where = Object.prototype.hasOwnProperty.call(ATTACHED_TO, attached) ? ATTACHED_TO[attached] : '';
    lines.push(`The tenant-tag guard was found${policy ? `: the service control policy ${policy}` : ''}${where ? `, ${where}` : ''}.`);
    if (detail) lines.push(detail);
  } else if (state === 'not_found') {
    lines.push(GUARD_NOT_FOUND_NOTE);
    if (detail) lines.push(detail);
    lines.push(GUARD_WITHOUT_NOTE, GUARD_OPT_IN_NOTE);
  } else {
    lines.push(GUARD_UNKNOWN_NOTE, detail || GUARD_UNKNOWN_FALLBACK);
  }
  const checked = typeof guard?.checked_at === 'string' && guard.checked_at.trim() !== '' ? guard.checked_at : null;
  return { state, ...GUARD_BADGE[state], lines, checkedAt: checked };
}

export interface SharedAccountRow {
  key: string;
  /** The account's alias, else its id masked to the last four digits. Never a full account id. */
  account: string;
  region: string;
  /** The tenant ids that share the account, each once. */
  tenants: string[];
  guard: GuardView;
}

/** The shared accounts of the answer, by account and Region. Anything that is not a list is no rows. */
export function sharedAccountRows(accounts: unknown): SharedAccountRow[] {
  if (!Array.isArray(accounts)) return [];
  return accounts
    .filter((row): row is SharedAccount => typeof row === 'object' && row !== null && !Array.isArray(row))
    .map((row, index) => {
      const account = accountLabel({ account_alias: row.account_alias, account_id: row.account_id, agent_arn: null }) || 'Account not named';
      const region = typeof row.region === 'string' ? row.region.trim() : '';
      const tenants = Array.isArray(row.tenants) ? row.tenants.filter((t): t is string => typeof t === 'string' && t.trim() !== '').map((t) => t.trim()) : [];
      return {
        key: `${account}/${region}/${index}`,
        account,
        region: region || 'Region not named',
        tenants: [...new Set(tenants)],
        guard: guardView(row.tenant_tag_guard),
      };
    })
    .sort((a, b) => a.account.localeCompare(b.account) || a.region.localeCompare(b.region) || a.key.localeCompare(b.key));
}

export const SHARED_ACCOUNTS_INTRO =
  'Accounts in which the cells of several tenants run. There, the tenant-id tag on a Runtime decides which tenant an agent belongs to, and with that who is shown it and who may contain and release it. The tenant-tag guard is a service control policy that keeps the principals of one tenant from changing that tag for another tenant. The portal only reports whether it found the guard.';

/** Said when the list could not be read: the state of every guard is then unknown, never verified. */
export const SHARED_ACCOUNTS_UNREAD =
  'The accounts that several tenants share could not be read, so whether the tenant-tag guard is attached to them is not known.';

/** What the Containment tab says about the tag that decides the tenant in a shared account. */
export const SHARED_ACCOUNT_TENANT_NOTE =
  'Several tenants share this agent’s account, so the tenant-id tag on its Runtime decides which tenant it belongs to, and with that who may contain and release it.';

const GUARD_SENTENCE: Record<GuardState, string> = {
  verified: 'The tenant-tag guard was found on this account.',
  not_found: 'The tenant-tag guard was not found in a form that binds this account, so the portal saw nothing that keeps a principal of another tenant from changing that tag.',
  unknown: 'Whether a tenant-tag guard protects that tag on this account could not be checked.',
};

/**
 * The line the Containment tab shows for an agent in a shared account, or null for any other
 * agent. Only the boolean `true` counts as shared, and only the word `verified` as verified:
 * a guard state that is null, missing or unknown reads as not checked.
 */
export function sharedAccountNote(view: { shared_account?: unknown; tenant_tag_guard?: unknown } | null | undefined): string | null {
  if (view?.shared_account !== true) return null;
  return `${SHARED_ACCOUNT_TENANT_NOTE} ${GUARD_SENTENCE[guardState(view.tenant_tag_guard)]}`;
}
