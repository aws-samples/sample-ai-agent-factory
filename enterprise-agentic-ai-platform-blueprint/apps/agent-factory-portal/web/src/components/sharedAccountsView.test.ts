// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { describe, expect, it } from 'vitest';
import type { SharedAccount } from '../api/client';
import { withCause } from './shared/sentence';
import cardSrc from './SharedAccountsCard.tsx?raw';
import {
  GUARD_DEPLOY_NOTE,
  GUARD_NOT_FOUND_NOTE,
  GUARD_UNKNOWN_FALLBACK,
  GUARD_UNKNOWN_NOTE,
  SHARED_ACCOUNTS_INTRO,
  SHARED_ACCOUNTS_UNREAD,
  SHARED_ACCOUNT_TENANT_NOTE,
  guardState,
  guardView,
  sharedAccountNote,
  sharedAccountRows,
} from './sharedAccountsView';

// A placeholder account id: one repeated digit, as the repository's leak guard requires.
const ACCOUNT = '1'.repeat(12);

const SHARED: SharedAccount = {
  account_id: ACCOUNT,
  account_alias: 'platform',
  region: 'eu-west-1',
  tenants: ['tenant-a', 'tenant-b'],
  tenant_tag_guard: { state: 'verified', checked_at: '2026-11-29T10:00:00Z', policy_name: 'AgenticAI-SCP-14-TenantTagGuard', attached_to: 'account' },
};

describe('the state of the guard', () => {
  it('reads the three states', () => {
    expect(guardState('verified')).toBe('verified');
    expect(guardState('not_found')).toBe('not_found');
    expect(guardState('unknown')).toBe('unknown');
    expect(guardState(' VERIFIED ')).toBe('verified');
  });

  it('takes nothing but the word "verified" for verified', () => {
    for (const other of ['verified_partially', 'ok', 'true', 'attached', 'found', 'yes', '', null, undefined, true, 1, {}]) {
      expect(guardState(other)).toBe('unknown');
    }
  });
});

describe('the guard of one account', () => {
  it('names the policy and where it is attached when the guard was verified', () => {
    const view = guardView(SHARED.tenant_tag_guard);
    expect(view.label).toBe('Verified');
    expect(view.lines).toEqual(['The tenant-tag guard was found: the service control policy AgenticAI-SCP-14-TenantTagGuard, attached to this account.']);
    expect(view.checkedAt).toBe('2026-11-29T10:00:00Z');
    expect(guardView({ state: 'verified', policy_name: 'Guard', attached_to: 'ou' }).lines[0]).toBe(
      'The tenant-tag guard was found: the service control policy Guard, attached to an organizational unit above this account.',
    );
    expect(guardView({ state: 'verified', policy_name: 'Guard', attached_to: 'root' }).lines[0]).toContain('attached to the root of the organization');
  });

  it('says no more than it was told about a verified guard', () => {
    expect(guardView({ state: 'verified' }).lines).toEqual(['The tenant-tag guard was found.']);
    expect(guardView({ state: 'verified', attached_to: 'somewhere' }).lines).toEqual(['The tenant-tag guard was found.']);
    expect(guardView({ state: 'verified' }).checkedAt).toBeNull();
  });

  it('says what to deploy when the guard was not found, with the API’s sentence between', () => {
    const view = guardView({ state: 'not_found', detail: 'Statements with the guard’s names were found, but they differ.' });
    expect(view.label).toBe('Not found');
    expect(view.lines).toEqual([GUARD_NOT_FOUND_NOTE, 'Statements with the guard’s names were found, but they differ.', GUARD_DEPLOY_NOTE]);
    expect(guardView({ state: 'not_found' }).lines).toEqual([GUARD_NOT_FOUND_NOTE, GUARD_DEPLOY_NOTE]);
    expect(GUARD_DEPLOY_NOTE).toContain('attach the blueprint’s tenant-tag guard to this account from the management account');
  });

  it('claims no more of a guard that was not found than every reason for that state has in common', () => {
    // The API answers `not_found` also for an account no service control policy binds, and for
    // statements attached in a form that matches nothing in the account's partition.
    const management =
      'This account is the management account of its organization. A service control policy does not bind the management account, so the guard has no effect here, whatever is attached.';
    const view = guardView({ state: 'not_found', detail: management });
    expect(view.lines).toEqual([GUARD_NOT_FOUND_NOTE, management, GUARD_DEPLOY_NOTE]);
    expect(GUARD_NOT_FOUND_NOTE).toBe('The tenant-tag guard was not found in a form that binds this account.');
    // Nothing says that no policy is attached: on such an account one can be, to no effect.
    expect(view.lines.join(' ')).not.toMatch(/No service control policy|was found on this account or above it/);
    // What to attach is said for the case it fits, not as what would guard this account.
    expect(GUARD_DEPLOY_NOTE).toMatch(/^Where statements are missing or were changed, attach /);
    expect(GUARD_DEPLOY_NOTE).not.toMatch(/^To guard the tag/);
    // The twin: a guard that was found is said to be found, with no such sentence.
    expect(guardView({ state: 'verified', policy_name: 'Guard', attached_to: 'account' }).lines).toEqual([
      'The tenant-tag guard was found: the service control policy Guard, attached to this account.',
    ]);
  });

  it('says why the guard could not be checked', () => {
    const view = guardView({ state: 'unknown', detail: 'The account is not in the portal’s organization.' });
    expect(view.label).toBe('Not checked');
    expect(view.lines).toEqual([GUARD_UNKNOWN_NOTE, 'The account is not in the portal’s organization.']);
    expect(guardView({ state: 'unknown' }).lines).toEqual([GUARD_UNKNOWN_NOTE, GUARD_UNKNOWN_FALLBACK]);
  });

  it('shows a guard the API did not send, or a state it does not know, as not checked: never as verified', () => {
    for (const guard of [null, undefined, {} as never, { state: 'pending' }, { state: '' }]) {
      const view = guardView(guard);
      expect(view.state).toBe('unknown');
      expect(view.label).toBe('Not checked');
      expect(view.lines[0]).toBe(GUARD_UNKNOWN_NOTE);
      expect(view.lines.join(' ')).not.toMatch(/was found/);
    }
  });

  it('does not mark a guard that was not found, or not checked, as good', () => {
    expect(guardView({ state: 'verified' }).cls).toMatch(/emerald/);
    expect(guardView({ state: 'not_found' }).cls).not.toMatch(/emerald|green/);
    expect(guardView({ state: 'unknown' }).cls).not.toMatch(/emerald|green/);
  });

  it('masks an account id in a sentence the API sends', () => {
    expect(guardView({ state: 'unknown', detail: `The policies of account ${ACCOUNT} could not be listed.` }).lines[1]).toBe(
      'The policies of account ••••1111 could not be listed.',
    );
  });
});

describe('the shared accounts of the answer', () => {
  it('lists each account with its tenants and its guard', () => {
    const [row] = sharedAccountRows([SHARED]);
    expect(row.account).toBe('platform');
    expect(row.region).toBe('eu-west-1');
    expect(row.tenants).toEqual(['tenant-a', 'tenant-b']);
    expect(row.guard.state).toBe('verified');
  });

  it('shows an account by its alias, else masked: never an account id in full', () => {
    const rows = sharedAccountRows([{ account_id: ACCOUNT, region: 'eu-west-1', tenants: ['a', 'b'] }]);
    expect(rows[0].account).toBe('••••1111');
    expect(JSON.stringify(rows)).not.toContain(ACCOUNT);
  });

  it('names each tenant once, and tolerates a row that names none', () => {
    expect(sharedAccountRows([{ tenants: ['a', ' a ', 'b', ''] }])[0].tenants).toEqual(['a', 'b']);
    expect(sharedAccountRows([{ account_alias: 'ws' } as SharedAccount])[0].tenants).toEqual([]);
    expect(cardSrc).toContain('<span className="text-slate-600">Not said</span>');
  });

  it('orders them by account and Region, and finds no row in anything that is not a list', () => {
    const rows = sharedAccountRows([{ ...SHARED, account_alias: 'ws2' }, SHARED, { ...SHARED, region: 'eu-central-1' }]);
    expect(rows.map((r) => `${r.account}/${r.region}`)).toEqual(['platform/eu-central-1', 'platform/eu-west-1', 'ws2/eu-west-1']);
    for (const other of [null, undefined, {}, { accounts: [SHARED] }, 'x', [null, 3, 'x']]) {
      expect(sharedAccountRows(other)).toEqual([]);
    }
  });
});

describe('the "Shared accounts" section of the fleet page', () => {
  it('is absent while it loads, against an API that does not serve it, and when no account is shared', () => {
    expect(cardSrc).toContain('if (loading || isNotFound(cause)) return null;');
    expect(cardSrc).toContain('if (!error && rows.length === 0) return null;');
    expect(cardSrc.indexOf('if (loading || isNotFound(cause)) return null;')).toBeLessThan(cardSrc.indexOf('<section'));
  });

  it('says that the guard’s state is not known when the read fails, and shows no row then: never verified', () => {
    // A 403 or a 503 is an error, not a 404: `isNotFound` is false for both (see the client test).
    expect(cardSrc).toContain('const rows = error ? [] : sharedAccountRows(data);');
    expect(cardSrc).toContain('<ErrorCard title="Couldn’t load the shared accounts" message={withCause(SHARED_ACCOUNTS_UNREAD, error)} onRetry={reload} />');
    // The cause follows as a sentence of its own: one that is only a status is closed with a full stop.
    expect(withCause(SHARED_ACCOUNTS_UNREAD, 'Request failed with status code 502')).toBe(`${SHARED_ACCOUNTS_UNREAD} Request failed with status code 502.`);
    expect(withCause(SHARED_ACCOUNTS_UNREAD, 'The shared accounts are shown to the platform, security and SRE roles.')).toBe(
      `${SHARED_ACCOUNTS_UNREAD} The shared accounts are shown to the platform, security and SRE roles.`,
    );
    expect(SHARED_ACCOUNTS_UNREAD).toContain('is not known');
    expect(SHARED_ACCOUNTS_UNREAD).not.toMatch(/verified|was found/i);
    // The rows are rendered only in the branch without an error.
    expect(cardSrc.indexOf('{error ? (')).toBeLessThan(cardSrc.indexOf('{rows.map((row) => ('));
  });

  it('only reads: one request, and no control of its own', () => {
    expect([...cardSrc.matchAll(/(\w+Api)\.(\w+)\(/g)].map((m) => `${m[1]}.${m[2]}`)).toEqual(['fleetApi.sharedAccounts']);
    expect(cardSrc.match(/<(a|button|input|select|textarea|form|Link)\b/g)).toBeNull();
    expect(cardSrc).not.toMatch(/href=|onClick=|https?:\/\//);
  });

  it('says what the tag decides, what the guard is, and that the portal only reports it', () => {
    expect(SHARED_ACCOUNTS_INTRO).toContain('the tenant-id tag on a Runtime decides which tenant an agent belongs to');
    expect(SHARED_ACCOUNTS_INTRO).toContain('a service control policy');
    expect(SHARED_ACCOUNTS_INTRO).toContain('The portal only reports whether it found the guard.');
    expect(cardSrc).toContain('{SHARED_ACCOUNTS_INTRO}');
  });
});

describe('the line on the Containment tab', () => {
  it('says that the tag decides the tenant, and what was found of the guard', () => {
    expect(sharedAccountNote({ shared_account: true, tenant_tag_guard: 'verified' })).toBe(
      `${SHARED_ACCOUNT_TENANT_NOTE} The tenant-tag guard was found on this account.`,
    );
    expect(sharedAccountNote({ shared_account: true, tenant_tag_guard: 'not_found' })).toBe(
      `${SHARED_ACCOUNT_TENANT_NOTE} The tenant-tag guard was not found in a form that binds this account, so the portal saw nothing that keeps a principal of another tenant from changing that tag.`,
    );
    expect(SHARED_ACCOUNT_TENANT_NOTE).toContain('the tenant-id tag on its Runtime decides which tenant it belongs to');
    expect(SHARED_ACCOUNT_TENANT_NOTE).toContain('who may contain and release it');
  });

  it('says that the guard could not be checked for a state that is null, missing or unknown: never that it was found', () => {
    for (const guard of [null, undefined, 'unknown', 'pending', '']) {
      const note = sharedAccountNote({ shared_account: true, tenant_tag_guard: guard });
      expect(note).toBe(`${SHARED_ACCOUNT_TENANT_NOTE} Whether a tenant-tag guard protects that tag on this account could not be checked.`);
      expect(note).not.toMatch(/was found on this account/);
    }
  });

  it('is shown only for an agent in a shared account: only the boolean true counts', () => {
    for (const shared of [false, undefined, null, 'true', 1]) {
      expect(sharedAccountNote({ shared_account: shared, tenant_tag_guard: 'verified' })).toBeNull();
    }
    // An older API sends neither field.
    expect(sharedAccountNote({})).toBeNull();
    expect(sharedAccountNote(null)).toBeNull();
    expect(sharedAccountNote(undefined)).toBeNull();
  });
});
