// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { describe, expect, it } from 'vitest';
import type { SharedAccount } from '../api/client';
import { withCause } from './shared/sentence';
import cardSrc from './SharedAccountsCard.tsx?raw';
import {
  GUARD_GUIDE_SECTION,
  GUARD_NOT_FOUND_NOTE,
  GUARD_OPT_IN_NOTE,
  GUARD_UNKNOWN_FALLBACK,
  GUARD_UNKNOWN_NOTE,
  GUARD_WITHOUT_NOTE,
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

// The blueprint's operator guide, when it is in the tree beside the front end: the page names one of its sections.
const guideSources = import.meta.glob('../../../../../docs/AGENT_FACTORY_PORTAL.md', { query: '?raw', import: 'default', eager: true }) as Record<string, string>;
const guideSrc = Object.values(guideSources)[0] ?? '';

/** The text under a heading of the guide, up to the next heading of its level or above. Empty when there is no such heading. */
function guideSection(title: string): string {
  const lines = guideSrc.split('\n');
  const start = lines.findIndex((line) => /^#{1,6} /.test(line) && line.replace(/^#+ /, '').trim() === title);
  if (start < 0) return '';
  const level = /^#+/.exec(lines[start])?.[0].length ?? 0;
  const rest = lines.slice(start + 1);
  const end = rest.findIndex((line) => new RegExp(`^#{1,${level}} `).test(line));
  return rest.slice(0, end < 0 ? undefined : end).join('\n');
}

// The three reasons the API answers `not_found` for, in sentences of its kind.
const DIFFERS = 'Statements with the guard’s names were found, but they differ.';
const MANAGEMENT =
  'This account is the management account of its organization. A service control policy does not bind the management account, so the guard has no effect here, whatever is attached.';
const OTHER_PARTITION = 'The statements are attached in a form that matches nothing in the partition of this account.';

/** A sentence, or a clause after a comma or a colon, that opens with what to do. */
const INSTRUCTION = /(^|[.!?:;,] )(attach|deploy|apply|add|enable|turn on|run|set|ask|contact)\b/i;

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

  it('says what the state means when the guard was not found, after the API’s sentence', () => {
    const view = guardView({ state: 'not_found', detail: DIFFERS });
    expect(view.label).toBe('Not found');
    expect(view.lines).toEqual([GUARD_NOT_FOUND_NOTE, DIFFERS, GUARD_WITHOUT_NOTE, GUARD_OPT_IN_NOTE]);
    expect(guardView({ state: 'not_found' }).lines).toEqual([GUARD_NOT_FOUND_NOTE, GUARD_WITHOUT_NOTE, GUARD_OPT_IN_NOTE]);
    // What holds in an account the guard does not bind: a statement, in the words of the operator guide.
    expect(GUARD_WITHOUT_NOTE).toBe('Without the guard, whoever may tag a Runtime or a Tool Gateway in this account decides its tenant.');
  });

  it('claims no more of a guard that was not found than every reason for that state has in common', () => {
    // The API answers `not_found` also for an account no service control policy binds, and for
    // statements attached in a form that matches nothing in the account's partition.
    const view = guardView({ state: 'not_found', detail: MANAGEMENT });
    expect(view.lines).toEqual([GUARD_NOT_FOUND_NOTE, MANAGEMENT, GUARD_WITHOUT_NOTE, GUARD_OPT_IN_NOTE]);
    expect(GUARD_NOT_FOUND_NOTE).toBe('The tenant-tag guard was not found in a form that binds this account.');
    // Nothing says that no policy is attached: on such an account one can be, to no effect.
    expect(view.lines.join(' ')).not.toMatch(/No service control policy|was found on this account or above it/);
    // The page's own sentences are the same for all three reasons: none is worded for one case only.
    for (const detail of [DIFFERS, MANAGEMENT, OTHER_PARTITION]) {
      expect(guardView({ state: 'not_found', detail }).lines.filter((line) => line !== detail)).toEqual([GUARD_NOT_FOUND_NOTE, GUARD_WITHOUT_NOTE, GUARD_OPT_IN_NOTE]);
    }
    // The twin: a guard that was found is said to be found, with no such sentence.
    expect(guardView({ state: 'verified', policy_name: 'Guard', attached_to: 'account' }).lines).toEqual([
      'The tenant-tag guard was found: the service control policy Guard, attached to this account.',
    ]);
  });

  it('tells nobody to attach the guard, whatever the reason it was not found', () => {
    // The page reports. When and how the guard is attached is for the operator guide to say, so
    // no sentence of the page's own opens with what to do, as a sentence or as a clause
    // ("Where statements are missing or were changed, attach ..." was one), names this account
    // as where to attach it, or says that it is due.
    for (const detail of [undefined, DIFFERS, MANAGEMENT, OTHER_PARTITION]) {
      const own = guardView({ state: 'not_found', detail }).lines.filter((line) => line !== detail);
      for (const line of own) {
        expect(line).not.toMatch(INSTRUCTION);
        expect(line).not.toMatch(/\b(now|must|should|needs? to|ha(s|ve) to|required?)\b/i);
        expect(line).not.toMatch(/\bto this account\b/i);
      }
      // All of the page's own sentences were read: what was found, what it means, what the guard is.
      expect(own).toHaveLength(3);
    }
    // The rule finds the sentence this replaces, and an instruction that opens a sentence.
    expect('Where statements are missing or were changed, attach the blueprint’s tenant-tag guard to this account from the management account of the organization.').toMatch(INSTRUCTION);
    expect('Attach the guard to this account.').toMatch(INSTRUCTION);
    // The twin: who attaches the guard, and from where, is still said, as what the guard is.
    expect(GUARD_OPT_IN_NOTE).toMatch(/^The guard is an opt-in that the organization’s administrators attach from the blueprint’s management stage\. /);
    expect(GUARD_OPT_IN_NOTE).not.toMatch(INSTRUCTION);
  });

  it('names the section of the operator guide that says when and how, by its title', () => {
    expect(GUARD_GUIDE_SECTION).toBe('Accounts shared by several tenants');
    expect(GUARD_OPT_IN_NOTE).toMatch(/ The portal’s operator guide says when and how, under “Accounts shared by several tenants”\.$/);
    // Text only: the section holds no link (see "only reads" below), and the page repeats no step of the guide.
    expect(GUARD_OPT_IN_NOTE).not.toMatch(/https?:|\.md\b|--context|tenantTagGuardAccountIds|cdk |npx /);
    // Only an account whose guard was not found is pointed there: nothing is to be decided about the others here.
    for (const guard of [{ state: 'verified', policy_name: 'Guard', attached_to: 'account' }, { state: 'unknown', detail: 'The policies could not be listed.' }, null]) {
      expect(guardView(guard).lines.join(' ')).not.toMatch(/opt-in|operator guide|Without the guard/);
    }
  });

  it.skipIf(guideSrc === '')('points to a section the operator guide has, and that section says who attaches the guard', () => {
    // The title as the guide writes it, as a heading of its own.
    expect(guideSrc).toMatch(new RegExp(`^#{2,6} ${GUARD_GUIDE_SECTION}$`, 'm'));
    const section = guideSection(GUARD_GUIDE_SECTION);
    expect(section.length).toBeGreaterThan(500);
    // What the page says of the guard is what that section says: the management stage attaches it, as a service control policy.
    expect(section).toMatch(/`?management`? stage/);
    expect(section).toContain('service control policy');
    // What the page says holds without the guard is that section's own sentence, and "opt-in" is the guide's word for the guard.
    expect(section).toMatch(/without the guard, whoever may tag a Runtime or a Tool Gateway\b[^.]{0,40}\bdecides its tenant/);
    expect(guideSrc).toMatch(/opt-in service control policy/);
    // The twin: a title the guide does not have finds nothing.
    expect(guideSection('Accounts shared by no tenant')).toBe('');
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
