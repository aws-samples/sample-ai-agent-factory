// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { describe, expect, it } from 'vitest';
import type { FleetPostureAccount } from '../api/client';
import clientSrc from '../api/client.ts?raw';
import { FLEET_POSTURE_FLEET_READER, FLEET_POSTURE_ONE_TENANT } from '../api/wireFixtures';
import fleetSrc from './Fleet.tsx?raw';
import cardSrc from './FleetPostureCard.tsx?raw';
import viewSrc from './fleetPostureView.ts?raw';
import {
  AI_PROTECTION_NAME,
  GRANTED_NOTE,
  NONE_READABLE_NOTE,
  NOT_GRANTED_NOTE,
  POSTURE_SOURCES_NOTE,
  findingsLine,
  grantedLine,
  noneReadable,
  postureAccountRow,
  postureAccountRows,
  postureAccounts,
  sourceDetailOf,
  sourceStateOf,
} from './fleetPostureView';
import { documentScoped, scopeWording } from './shared/readScope';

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

  it('words `granted` as what the portal’s configuration says, never as what the cell did', () => {
    // The flag says that the reads were asked for. Whether the cell's reader holds them is in the states.
    expect(GRANTED_NOTE).toBe('The portal’s configuration says that this cell granted the posture reads, so they were asked for.');
    expect(GRANTED_NOTE).not.toMatch(/^The cell granted/);
    expect(viewSrc).not.toContain('The cell granted the portal the posture reads.');
  });
});

describe('a cell whose reader does not hold the reads', () => {
  const STATES = { guardduty: 'not_readable', security_hub: 'not_readable', inspector: 'not_applicable', access_analyzer: 'not_readable', config: 'not_readable' };
  const DETAILS = { guardduty: 'AccessDeniedException', security_hub: 'AccessDeniedException', inspector: null, access_analyzer: 'AccessDeniedException', config: 'AccessDeniedException' };
  const REFUSED: FleetPostureAccount = { account_alias: 'ws3', region: 'eu-west-1', granted: true, sources: STATES, source_details: DETAILS };

  it('says that the reads were asked for and that none could be made, which is how such a cell answers', () => {
    const row = postureAccountRow(REFUSED);
    expect(row.granted).toBe(`${GRANTED_NOTE} ${NONE_READABLE_NOTE}`);
    expect(NONE_READABLE_NOTE).toBe('None of them could be made. A cell whose reader was not deployed with the grant answers this way.');
    expect(noneReadable(STATES)).toBe(true);
    // Nothing on the card says that the cell granted the reads.
    expect(row.granted).not.toMatch(/The cell granted/);
  });

  it('shows why each source could not be read: the error code, labelled as one', () => {
    const row = postureAccountRow(REFUSED);
    expect(row.states.map((s) => [s.name, s.badge.label, s.detail])).toEqual([
      ['Amazon GuardDuty', 'Not readable', 'Error code: AccessDeniedException.'],
      ['AWS Security Hub CSPM', 'Not readable', 'Error code: AccessDeniedException.'],
      ['Amazon Inspector', 'Not applicable', null],
      ['IAM Access Analyzer', 'Not readable', 'Error code: AccessDeniedException.'],
      ['AWS Config', 'Not readable', 'Error code: AccessDeniedException.'],
    ]);
    expect(cardSrc).toContain('{state.detail && <dd className="basis-full text-xs text-slate-600 break-words">{state.detail}</dd>}');
  });

  it('does not say so while any read came back: a service that is off was read, and so was one that is on', () => {
    // The twins: one source answered (it is off, or it is on), so the reader holds the reads.
    expect(noneReadable({ ...STATES, config: 'not_enabled' })).toBe(false);
    expect(noneReadable({ ...STATES, guardduty: 'enabled' })).toBe(false);
    expect(postureAccountRow({ ...REFUSED, sources: { ...STATES, guardduty: 'enabled' } }).granted).toBe(GRANTED_NOTE);
    // Nor for a row that names no state, or none that failed.
    expect(noneReadable(undefined)).toBe(false);
    expect(noneReadable({})).toBe(false);
    expect(noneReadable({ inspector: 'not_applicable' })).toBe(false);
    expect(noneReadable(PLATFORM.sources)).toBe(false);
    // And never for a cell that did not grant them: that row keeps its own sentence.
    expect(grantedLine(false, STATES)).toBe(NOT_GRANTED_NOTE);
    expect(grantedLine(null, STATES)).toBeNull();
  });

  it('shows the API’s sentence for a service that is off, and masks an account id in it', () => {
    const off = postureAccountRow({
      account_alias: 'ws4',
      granted: true,
      sources: { guardduty: 'enabled', access_analyzer: 'not_enabled', config: 'not_readable' },
      source_details: {
        guardduty: null,
        access_analyzer: 'No external access analyzer is active in this account and Region. An analyzer in another account is not read.',
        config: `The recorder of account ${ACCOUNT} could not be described.`,
      },
    });
    const detail = Object.fromEntries(off.states.map((s) => [s.key, s.detail]));
    expect(detail.guardduty).toBeNull();
    expect(detail.access_analyzer).toBe('No external access analyzer is active in this account and Region. An analyzer in another account is not read.');
    expect(detail.config).toBe('The recorder of account ••••1111 could not be described.');
    expect(JSON.stringify(off)).not.toContain(ACCOUNT);
  });

  it('shows no reason for a row that carries none, as an API without the field sends it', () => {
    expect(postureAccountRow(WORKSTREAM).states.every((s) => s.detail === null)).toBe(true);
    for (const absent of [undefined, null, {}, [], 'AccessDenied']) {
      expect(sourceDetailOf(absent as FleetPostureAccount['source_details'], 'guardduty')).toBeNull();
    }
    expect(sourceDetailOf({ GuardDuty: ' AccessDenied ' }, 'guardduty')).toBe('Error code: AccessDenied.');
    expect(sourceDetailOf({ guardduty: '  ' }, 'guardduty')).toBeNull();
  });
});

describe('the findings of an account', () => {
  it('tells the findings that name an agent’s role from those that name no agent’s role, which are counted against no agent', () => {
    expect(findingsLine(WORKSTREAM)).toBe(
      'Unarchived GuardDuty findings that name the role of an agent here: 0. Unarchived GuardDuty findings here that name no agent’s role: 4. They are counted against no agent.',
    );
  });

  it('does not word the second count as the rest of the account: for a scoped caller it is not', () => {
    // A finding about the role of an agent the caller is not shown is in neither count.
    for (const scoped of [true, false]) {
      expect(findingsLine(WORKSTREAM, scoped)).not.toMatch(/Other unarchived|in this account/);
    }
  });

  it('tells a caller who reads by tenant whose agents the first count is counted among', () => {
    expect(findingsLine({ findings_attributed: 1, findings_not_attributed: 2 }, true)).toBe(
      'Unarchived GuardDuty findings that name the role of an agent you are shown here: 1. Unarchived GuardDuty findings here that name no agent’s role: 2. They are counted against no agent.',
    );
    // The twin: a caller who reads the fleet is sent the count over every agent.
    expect(findingsLine({ findings_attributed: 1, findings_not_attributed: 2 }, false)).not.toContain('you are shown');
    expect(findingsLine({ findings_attributed: 1, findings_not_attributed: 2 })).not.toContain('you are shown');
    expect(postureAccountRow(WORKSTREAM, 0, true).findings).toContain('of an agent you are shown here: 0.');
    expect(postureAccountRows([WORKSTREAM], true)[0].findings).toContain('you are shown');
    expect(postureAccountRows([WORKSTREAM])[0].findings).not.toContain('you are shown');
  });

  it('leaves out a count the row does not carry, and never shows it as zero', () => {
    expect(findingsLine({ findings_attributed: 2 })).toBe('Unarchived GuardDuty findings that name the role of an agent here: 2.');
    expect(findingsLine({ findings_not_attributed: 1 })).toBe('Unarchived GuardDuty findings here that name no agent’s role: 1. They are counted against no agent.');
    expect(findingsLine({})).toBeNull();
    expect(findingsLine({ findings_attributed: null, findings_not_attributed: null })).toBeNull();
    expect(findingsLine({ findings_attributed: Number.NaN })).toBeNull();
  });

  it('reads the count under the one name the API sends it by', () => {
    // `account_findings_not_attributed` is a field of an agent's GuardDuty source. A row of this answer never carries it.
    const row = { account_findings_not_attributed: 4 } as FleetPostureAccount;
    expect(findingsLine(row)).toBeNull();
    expect(viewSrc).not.toContain('account_findings_not_attributed');
    const rowType = clientSrc.slice(clientSrc.indexOf('export interface FleetPostureAccount {'), clientSrc.indexOf('export interface FleetPosture {'));
    expect(rowType).toContain('findings_not_attributed?: number | null;');
    expect(rowType).not.toContain('account_findings_not_attributed');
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
    expect(cardSrc).toContain('const rows = error ? [] : postureAccountRows(data, scoped);');
    expect(cardSrc).toContain('<ErrorCard title="Couldn’t load the posture sources" message={error} onRetry={reload} />');
  });

  it('takes its read from the fleet page and has no control of its own', () => {
    expect(cardSrc).not.toMatch(/\w+Api\.\w+\(/);
    expect(fleetSrc).toContain("read('posture', fleetApi.posture, retry)");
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
    // The scope is known before the rows are worded: their counts are counted as the caller reads.
    expect(cardSrc.indexOf('const scoped = documentScoped(')).toBeLessThan(cardSrc.indexOf('postureAccountRows(data, scoped)'));
    expect(scopeWording('postureIntro', false)).toBe('Which security services the portal could read in each account it reads agents in.');
    expect(scopeWording('postureIntro', true)).toBe('Which security services the portal could read in the accounts of your tenants’ cells.');
  });

  it('is mounted once on the fleet page, with the shared accounts after it', () => {
    expect(fleetSrc.match(/<FleetPostureCard\b/g)).toHaveLength(1);
    expect(fleetSrc.match(/<SharedAccountsCard\b/g)).toHaveLength(1);
    expect(fleetSrc.indexOf('<FleetPostureCard posture={posture} />')).toBeGreaterThan(fleetSrc.indexOf('aria-labelledby="fleet-health-heading"'));
    expect(fleetSrc.indexOf('<FleetPostureCard posture={posture} />')).toBeLessThan(fleetSrc.indexOf('<SharedAccountsCard />'));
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

describe('the answers the API itself gives (its wire fixtures)', () => {
  it('tells the cell whose reader holds the reads from the one whose reader does not, though both rows say `granted`', () => {
    const rows = postureAccountRows(FLEET_POSTURE_FLEET_READER, documentScoped(FLEET_POSTURE_FLEET_READER, null));
    expect(rows.map((row) => row.account)).toEqual(['place-one', 'place-two']);
    const [read, refused] = rows;
    expect(FLEET_POSTURE_FLEET_READER.accounts.map((account) => account.granted)).toEqual([true, true]);
    expect(read.granted).toBe(GRANTED_NOTE);
    expect(read.states.map((s) => s.badge.label)).toEqual(['Enabled', 'Not enabled', 'Enabled', 'Enabled', 'Enabled', 'Enabled']);
    expect(read.states.every((s) => s.detail === null)).toBe(true);
    expect(read.findings).toBe(
      'Unarchived GuardDuty findings that name the role of an agent here: 3. Unarchived GuardDuty findings here that name no agent’s role: 2. They are counted against no agent.',
    );
    expect(refused.granted).toBe(`${GRANTED_NOTE} ${NONE_READABLE_NOTE}`);
    expect(refused.states.map((s) => [s.badge.label, s.detail])).toEqual([
      ['Not readable', 'Error code: AccessDeniedException.'],
      ['Not readable', 'Error code: AccessDeniedException.'],
      ['Not applicable', null],
      ['Not readable', 'Error code: AccessDeniedException.'],
      ['Not readable', 'Error code: AccessDeniedException.'],
    ]);
    expect(refused.findings).toBeNull();
  });

  it('words the counts of a caller who reads by tenant as counted among what that caller is shown', () => {
    const scoped = documentScoped(FLEET_POSTURE_ONE_TENANT, null);
    expect(scoped).toBe(true);
    const [row] = postureAccountRows(FLEET_POSTURE_ONE_TENANT, scoped);
    const [account] = FLEET_POSTURE_ONE_TENANT.accounts;
    // The count of what names an agent's role is of the agents this caller is shown.
    expect(typeof account.findings_attributed).toBe('number');
    expect(row.findings).toContain(`Unarchived GuardDuty findings that name the role of an agent you are shown here: ${account.findings_attributed}.`);
    // The other count is said when the API sends it to this caller, as what names no agent's role, and left out when it does not.
    const others = account.findings_not_attributed;
    expect(row.findings?.includes(`Unarchived GuardDuty findings here that name no agent’s role: ${others}. They are counted against no agent.`)).toBe(typeof others === 'number');
    expect(row.findings).not.toMatch(/Other unarchived|in this account|null|undefined/);
    // The same account counts more for the fleet reader: a finding there names an agent this caller is not shown.
    expect(FLEET_POSTURE_FLEET_READER.accounts[0].findings_attributed).toBeGreaterThan(account.findings_attributed ?? 0);
    expect(JSON.stringify(postureAccountRows(FLEET_POSTURE_FLEET_READER))).not.toMatch(/\d{12}/);
  });
});
