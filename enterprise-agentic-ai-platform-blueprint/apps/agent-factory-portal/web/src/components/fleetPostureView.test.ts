// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { describe, expect, it } from 'vitest';
import type { FleetPostureAccount } from '../api/client';
import fleetSrc from './Fleet.tsx?raw';
import cardSrc from './FleetPostureCard.tsx?raw';
import viewSrc from './fleetPostureView.ts?raw';
import {
  AI_PROTECTION_NAME,
  GRANTED_NOTE,
  NOT_GRANTED_NOTE,
  POSTURE_SOURCES_NOTE,
  findingsLine,
  grantedLine,
  postureAccountRow,
  postureAccountRows,
  postureAccounts,
  sourceStateOf,
} from './fleetPostureView';
import { scopeWording } from './shared/readScope';

// A placeholder account id: one repeated digit, as the repository's leak guard requires.
const ACCOUNT = '1'.repeat(12);

/** The cell the design reads live: GuardDuty on, AI Protection off, everything else off. */
const WORKSTREAM: FleetPostureAccount = {
  account_alias: 'workstream-ws2',
  region: 'eu-west-1',
  granted: true,
  sources: { guardduty: 'enabled', security_hub: 'not_enabled', inspector: 'not_enabled', access_analyzer: 'not_enabled', config: 'not_enabled' },
  ai_protection: 'not_enabled',
  findings_attributed: 0,
  findings_not_attributed: 4,
};

/** A cell that did not opt in. */
const PLATFORM: FleetPostureAccount = {
  account_alias: 'platform',
  region: 'eu-west-1',
  granted: false,
  sources: { guardduty: 'not_granted', security_hub: 'not_granted', inspector: 'not_granted', access_analyzer: 'not_granted', config: 'not_granted' },
  ai_protection: null,
  findings_attributed: null,
  findings_not_attributed: null,
};

describe('the rows of the answer', () => {
  it('takes them from a document, or as a bare list', () => {
    expect(postureAccounts({ generated_at: '2026-11-29T10:00:00Z', accounts: [WORKSTREAM, PLATFORM] })).toEqual([WORKSTREAM, PLATFORM]);
    expect(postureAccounts([WORKSTREAM])).toEqual([WORKSTREAM]);
  });

  it('finds no row in anything else', () => {
    for (const other of [null, undefined, {}, { accounts: null }, { accounts: 'none' }, 'accounts', 3, [null, 'x', 3, []]]) {
      expect(postureAccounts(other)).toEqual([]);
    }
  });
});

describe('the state of a source in a row', () => {
  it('reads it from a map or from a list', () => {
    expect(sourceStateOf(WORKSTREAM.sources, 'guardduty')).toBe('enabled');
    expect(sourceStateOf({ GuardDuty: 'enabled' }, 'guardduty')).toBe('enabled');
    expect(sourceStateOf([{ source: 'security_hub', state: 'not_enabled' }], 'security_hub')).toBe('not_enabled');
  });

  it('is null for a source the row does not name', () => {
    expect(sourceStateOf(WORKSTREAM.sources, 'macie')).toBeNull();
    expect(sourceStateOf([{ source: 'security_hub', state: 'not_enabled' }], 'config')).toBeNull();
    expect(sourceStateOf(null, 'guardduty')).toBeNull();
    expect(sourceStateOf(undefined, 'guardduty')).toBeNull();
  });
});

describe('one account', () => {
  it('shows the five sources in their fixed order, with AI Protection under GuardDuty', () => {
    const row = postureAccountRow(WORKSTREAM);
    expect(row.account).toBe('workstream-ws2');
    expect(row.region).toBe('eu-west-1');
    expect(row.states.map((s) => [s.name, s.badge.label])).toEqual([
      ['Amazon GuardDuty', 'Enabled'],
      [AI_PROTECTION_NAME, 'Not enabled'],
      ['AWS Security Hub CSPM', 'Not enabled'],
      ['Amazon Inspector', 'Not enabled'],
      ['IAM Access Analyzer', 'Not enabled'],
      ['AWS Config', 'Not enabled'],
    ]);
  });

  it('states a cell that did not grant the reads as that, source by source, and says nothing of AI Protection or findings', () => {
    const row = postureAccountRow(PLATFORM);
    expect(row.granted).toBe(NOT_GRANTED_NOTE);
    expect(row.states.map((s) => s.badge.label)).toEqual(Array(5).fill('Not granted by the cell'));
    expect(row.states.map((s) => s.name)).not.toContain(AI_PROTECTION_NAME);
    expect(row.findings).toBeNull();
    // The twin: the cell that granted them says so and shows what was read.
    expect(postureAccountRow(WORKSTREAM).granted).toBe(GRANTED_NOTE);
    expect(postureAccountRow(WORKSTREAM).findings).not.toBeNull();
  });

  it('shows a state the row does not carry, or a word it does not know, as not known: never as enabled and never as off', () => {
    const row = postureAccountRow({ account_alias: 'ws3', region: 'eu-west-1', sources: { guardduty: 'on' } });
    expect(row.states.map((s) => s.badge.label)).toEqual(Array(5).fill('Not known'));
    expect(postureAccountRow({ account_alias: 'ws3', ai_protection: 'trial' }).states[1]).toMatchObject({ name: AI_PROTECTION_NAME, badge: { label: 'Not known' } });
    expect(row.granted).toBeNull();
  });

  it('shows an account by its alias, else masked: never an account id in full', () => {
    expect(postureAccountRow({ account_id: ACCOUNT, region: 'eu-west-1' }).account).toBe('••••1111');
    expect(postureAccountRow({ account_alias: 'ws2', account_id: ACCOUNT }).account).toBe('ws2');
    expect(postureAccountRow({}).account).toBe('Account not named');
    expect(postureAccountRow({}).region).toBe('Region not named');
    expect(JSON.stringify(postureAccountRows([{ account_id: ACCOUNT, region: 'eu-west-1' }]))).not.toContain(ACCOUNT);
  });

  it('says whether the cell granted the reads only when the row says so', () => {
    expect(grantedLine(true)).toBe(GRANTED_NOTE);
    expect(grantedLine(false)).toBe(NOT_GRANTED_NOTE);
    for (const unsaid of [null, undefined, 'true', 1]) {
      expect(grantedLine(unsaid)).toBeNull();
    }
  });
});

describe('the findings of an account', () => {
  it('tells the findings that name an agent’s role from the others, which are counted against no agent', () => {
    expect(findingsLine(WORKSTREAM)).toBe(
      'Unarchived GuardDuty findings that name the role of an agent here: 0. Other unarchived GuardDuty findings in this account: 4. They are counted against no agent.',
    );
  });

  it('leaves out a count the row does not carry, and never shows it as zero', () => {
    expect(findingsLine({ findings_attributed: 2 })).toBe('Unarchived GuardDuty findings that name the role of an agent here: 2.');
    expect(findingsLine({ findings_not_attributed: 1 })).toBe('Other unarchived GuardDuty findings in this account: 1. They are counted against no agent.');
    expect(findingsLine({})).toBeNull();
    expect(findingsLine({ findings_attributed: null, findings_not_attributed: null })).toBeNull();
    expect(findingsLine({ findings_attributed: Number.NaN })).toBeNull();
  });

  it('reads the other findings under the name an agent’s posture uses for them, when the row uses that name', () => {
    expect(findingsLine({ account_findings_not_attributed: 4 })).toBe('Other unarchived GuardDuty findings in this account: 4. They are counted against no agent.');
    // The row's own name wins when both are sent.
    expect(findingsLine({ findings_not_attributed: 1, account_findings_not_attributed: 4 })).toContain('in this account: 1.');
  });
});

describe('the accounts of the answer', () => {
  it('lists them by account and Region, so the order is stable', () => {
    const rows = postureAccountRows({ accounts: [WORKSTREAM, PLATFORM, { ...WORKSTREAM, region: 'eu-central-1' }] });
    expect(rows.map((r) => `${r.account}/${r.region}`)).toEqual(['platform/eu-west-1', 'workstream-ws2/eu-central-1', 'workstream-ws2/eu-west-1']);
    expect(new Set(rows.map((r) => r.key)).size).toBe(3);
  });
});

describe('the "Posture sources" section of the fleet page', () => {
  it('is absent while it loads, against an API that does not serve it, and when no account is listed', () => {
    expect(cardSrc).toContain('if (loading || isNotFound(cause)) return null;');
    expect(cardSrc).toContain('if (!error && rows.length === 0) return null;');
    expect(cardSrc.indexOf('if (loading || isNotFound(cause)) return null;')).toBeLessThan(cardSrc.indexOf('<section'));
  });

  it('shows any other failure as one, with Retry: it is never taken for a missing feature', () => {
    expect(cardSrc).toContain('const rows = error ? [] : postureAccountRows(data);');
    expect(cardSrc).toContain('<ErrorCard title="Couldn’t load the posture sources" message={error} onRetry={reload} />');
  });

  it('only reads: one request, and no control of its own', () => {
    expect([...cardSrc.matchAll(/(\w+Api)\.(\w+)\(/g)].map((m) => `${m[1]}.${m[2]}`)).toEqual(['fleetApi.posture']);
    expect(cardSrc.match(/<(a|button|input|select|textarea|form|Link)\b/g)).toBeNull();
    expect(cardSrc).not.toMatch(/href=|onClick=|https?:\/\//);
  });

  it('says that a service that is off is no finding about an agent, and names who decides', () => {
    expect(POSTURE_SOURCES_NOTE).toContain('raises no risk level');
    expect(POSTURE_SOURCES_NOTE).toContain('a decision for the owner of the account');
    expect(POSTURE_SOURCES_NOTE).toContain('the portal enables nothing');
    expect(cardSrc).toContain("{scopeWording('postureIntro', scoped)} {POSTURE_SOURCES_NOTE}");
  });

  it('words what it covers from the document’s own scope, and from the profile for a bare list', () => {
    expect(cardSrc).toContain('const scoped = documentScoped(Array.isArray(data) ? null : data, user);');
    expect(scopeWording('postureIntro', false)).toBe('Which security services the portal could read in each account it reads agents in.');
    expect(scopeWording('postureIntro', true)).toBe('Which security services the portal could read in the accounts of your tenants’ cells.');
  });

  it('is mounted once on the fleet page, with the shared accounts after it', () => {
    expect(fleetSrc.match(/<FleetPostureCard\b/g)).toHaveLength(1);
    expect(fleetSrc.match(/<SharedAccountsCard\b/g)).toHaveLength(1);
    expect(fleetSrc.indexOf('<FleetPostureCard />')).toBeGreaterThan(fleetSrc.indexOf('aria-labelledby="fleet-health-heading"'));
    expect(fleetSrc.indexOf('<FleetPostureCard />')).toBeLessThan(fleetSrc.indexOf('<SharedAccountsCard />'));
    expect(fleetSrc.indexOf('<SharedAccountsCard />')).toBeLessThan(fleetSrc.indexOf('aria-labelledby="fleet-observed"'));
  });

  it('takes the names and the states of the sources from their own small module, not from the wording of an agent’s tab', () => {
    // The fleet page is in the first download. The tab's wording is not, and must not be pulled into it.
    expect(viewSrc).toContain("from './governance/agent-tabs/postureSources';");
    for (const source of [viewSrc, cardSrc, fleetSrc]) {
      expect(source).not.toMatch(/agent-tabs\/(postureView|dataAccessView|PostureTab|DataAccessTab)'/);
    }
    // The page cannot be taken down by a section that fails to load: the two are part of it.
    expect(fleetSrc).toContain("import FleetPostureCard from './FleetPostureCard';");
    expect(fleetSrc).toContain("import SharedAccountsCard from './SharedAccountsCard';");
    expect(fleetSrc).not.toMatch(/\blazy\(|<Suspense\b/);
  });
});
