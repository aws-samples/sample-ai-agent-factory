// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it } from 'vitest';
import type { AgentCost, CostBudget, CostSummary } from '../../api/client';
import agentPageSrc from '../governance/AgentDetail.tsx?raw';
import tabSrc from '../governance/agent-tabs/CostTab.tsx?raw';
import { BilledCostBody } from './BilledCostCard';
import cardSrc from './BilledCostCard.tsx?raw';
import { CostSummaryView } from './CostOverview';
import pageSrc from './CostOverview.tsx?raw';
import {
  ACTIVATE_TAG_NOTE,
  AGENT_COST_STALE_NOTE,
  AGENT_COST_UNKNOWN_DETAIL,
  AGENT_COST_UNKNOWN_HEADING,
  APPLICATION_NOTE,
  BILLED_LABEL,
  BUDGET_NOT_FOUND_NOTE,
  COST_DISABLED_BODY,
  COST_DISABLED_TITLE,
  COST_LAG_NOTE,
  COST_NEVER_TITLE,
  COST_REFUSED_POINTER,
  COST_REFUSED_TITLE,
  COST_SOURCE_NOTE,
  COST_UNREADABLE_FALLBACK,
  COST_UNREADABLE_RETRY,
  COST_UNREADABLE_TITLE,
  COVERAGE_NOTE,
  DIMENSIONS,
  NOT_AVAILABLE,
  NOT_KNOWN,
  NO_VALUE,
  OTHER_ROW,
  RESOURCE_TAGS_NOTE,
  TAG_NOT_SEEN_NOTE,
  TAG_STATUS_ONLY_NOTE,
  TAG_UNKNOWN_NOTE,
  TRUNCATED_NOTE,
  USAGE_LABEL,
  accountRows,
  agentCostState,
  agentCostView,
  budgetLines,
  budgetRows,
  collectionLine,
  costState,
  costTiles,
  countedLine,
  dimensionView,
  lagNote,
  maskedAccount,
  money,
  moneyOrNot,
  notReadLine,
  percent,
  roleRefusal,
  statusOfTag,
  summaryNotes,
  summaryNotice,
  summaryWarning,
  tagBadge,
  tagCoverageView,
  tagRows,
  tagSourceText,
  tagStatus,
  tagUnavailableReason,
  withoutCostReaderLine,
} from './costView';

// A placeholder account id: one repeated digit, as the repository's leak guard requires.
const ACCOUNT = '3'.repeat(12);

/** The sentence the API sends about the lag (`LAG_NOTE` of its cost view). */
const API_LAG_NOTE = 'AWS Cost Explorer data can be up to 24 hours behind, and the figures of the current month are an estimate.';

// The API's own cost view, when its source is in the tree beside the front end: the sentences it sends.
const apiViewSources = import.meta.glob('../../../../api/portal_api/cost/view.py', { query: '?raw', import: 'default', eager: true }) as Record<string, string>;
const apiViewSrc = Object.values(apiViewSources)[0] ?? '';

/** A sentence the API's source assigns to a name over several lines, as the one text it is. Null when it assigns none so. */
function apiSentence(name: string): string | null {
  const found = new RegExp(`^${name} = \\(\\n((?:\\s+"[^"\\n]*"\\n)+)\\)`, 'm').exec(apiViewSrc);
  return found ? [...found[1].matchAll(/"([^"\n]*)"/g)].map((piece) => piece[1]).join('') : null;
}

/**
 * What the API says of a cost it does not show because the Runtime's own tags name no tenant
 * (`SEVERAL_SPELLINGS_DETAIL` of its cost view), and what it says where the tag names a tenant
 * the caller does not hold (`NOT_ATTRIBUTABLE_DETAIL`). Both as the API writes them.
 */
const API_SEVERAL_SPELLINGS =
  "The account of this agent's Runtime holds cells of more than one tenant, and a figure is of the whole account, in every Region. The tags of the Runtime hold the tenant-id key in more than one spelling, so they name no tenant, and the cost under its tags could be another tenant's. It is not shown to you.";
const API_NOT_ATTRIBUTABLE =
  "The account of this agent's Runtime holds cells of more than one tenant, and a figure is of the whole account, in every Region. The tenant-id tag of the Runtime names no tenant of that account that you hold, so the cost under its tags could be another tenant's. It is not shown to you.";

const BUDGET: CostBudget = {
  name: 'agenticai-nonprod-retail',
  account_alias: 'workstream-one',
  tenant_id: 'retail',
  environment: 'nonprod',
  state: 'ok',
  error_code: null,
  limit_usd: 500,
  actual_usd: 120.5,
  forecast_usd: 260,
  used_pct: 24.1,
  filter_tag_key: 'application-id',
  filter_tag_status: 'active',
  note: null,
};

const activeTag = (key: string, grouped = true) => ({ key, status: 'active', source: 'payer', what_to_do: null, active_since: null, grouped });

/** The answer of the API once every tag is active: two accounts read, one whose role could not be assumed. */
const OK: CostSummary = {
  state: 'ok',
  detail: null,
  collected_at: '2026-11-30T00:10:00Z',
  interval_hours: 12,
  month: '2026-11',
  previous_month: '2026-10',
  currency: 'USD',
  metric: 'UnblendedCost',
  excludes: ['Credit', 'Refund', 'Tax'],
  estimated: true,
  lag_note: API_LAG_NOTE,
  accounts: [
    {
      account_alias: 'workstream-one',
      account: '********3333',
      state: 'ok',
      error_code: null,
      detail: null,
      collected_at: '2026-11-30T00:09:40Z',
      month_to_date_usd: 1120.5,
      previous_month_usd: 2310.25,
      cells: ['retail/retail-agent/nonprod', 'travel/travel-agent/nonprod'],
    },
    { account_alias: 'platform', account: '********2222', state: 'ok', error_code: null, detail: null, collected_at: '2026-11-30T00:09:55Z', month_to_date_usd: 80, previous_month_usd: 75.5, cells: [] },
    {
      account_alias: 'workstream-three',
      account: '********5555',
      state: 'role_missing',
      error_code: 'AccessDenied',
      detail:
        'The cost reader role of this account could not be assumed (AccessDenied). Either the account has not deployed the role, or the role does not trust this portal’s collector with the external id it presents.',
      collected_at: '2026-11-30T00:09:58Z',
      month_to_date_usd: null,
      previous_month_usd: null,
      cells: ['claims/claims-agent/nonprod'],
    },
  ],
  accounts_without_cost_reader: ['workstream-two'],
  tags: [activeTag('agent-id'), activeTag('tenant-id'), activeTag('application-id'), activeTag('cost-centre'), activeTag('environment', false)],
  totals: { month_to_date_usd: 1200.5, previous_month_usd: 2385.75 },
  allocation: {
    agent: { tag_key: 'agent-id', available: true, allocated_usd: 800.25, unallocated_usd: 400.25, not_read_usd: 0, coverage_pct: 66.7 },
    tenant: { tag_key: 'tenant-id', available: true, allocated_usd: 900, unallocated_usd: 300.5, not_read_usd: 0, coverage_pct: 75 },
    application: { tag_key: 'application-id', available: true, allocated_usd: 900, unallocated_usd: 300.5, not_read_usd: 0, coverage_pct: 75 },
    cost_centre: { tag_key: 'cost-centre', available: true, allocated_usd: 0, unallocated_usd: 1200.5, not_read_usd: 0, coverage_pct: 0 },
  },
  by_agent: [
    { agent_tag: 'travel-agent', tenant_tag: 'travel', account_alias: 'workstream-one', agent_ref: 'recAlpha0001', month_to_date_usd: 600.25, previous_month_usd: 1500, folded: false },
    { agent_tag: 'retail-agent', tenant_tag: null, account_alias: 'workstream-one', agent_ref: null, month_to_date_usd: 200, previous_month_usd: 0, folded: false },
  ],
  by_tenant: [
    { value: 'travel', month_to_date_usd: 600.25, previous_month_usd: 1500, folded: false },
    { value: 'retail', month_to_date_usd: 299.75, previous_month_usd: 400, folded: false },
  ],
  by_application: [{ value: 'travel', month_to_date_usd: 600.25, previous_month_usd: 1500, folded: false }],
  by_cost_centre: [],
  budgets: [BUDGET],
  resource_tag_coverage: {
    runtimes_readable: 3,
    runtimes_unreadable: 1,
    by_key: {
      'agent-id': { tagged: 3, untagged: 0 },
      'tenant-id': { tagged: 2, untagged: 1 },
      'application-id': { tagged: 3, untagged: 0 },
      'cost-centre': { tagged: 1, untagged: 2 },
      environment: { tagged: 3, untagged: 0 },
    },
  },
  truncated: false,
  warnings: ['1 account(s) with a cost reader gave no figures, so their cost is in no total.'],
  read_scope: { mode: 'fleet', tenants: [] },
};

const withTag = (summary: CostSummary, key: string, status: string, source = 'payer'): CostSummary => ({
  ...summary,
  tags: (summary.tags ?? []).map((tag) => (tag.key === key ? { ...tag, status, source } : tag)),
});

const noFigure = { available: false, allocated_usd: null, unallocated_usd: null, not_read_usd: null, coverage_pct: null };

/** What the API's sentence for an inactive tag is (`WHAT_TO_DO` of its cost view). */
const API_ACTIVATE =
  'Activate this tag as a cost allocation tag in the payer account. It can take up to 24 hours to take effect, and it applies to cost from then on unless a backfill is requested.';
const API_BUDGET_NOT_FOUND = 'The account has no budget named agenticai-nonprod-retail. The cell’s Workload stack creates one when it is given a notification address.';

/** What was measured in the validation accounts: every tag inactive in the payer account, so no split has a figure. */
const INACTIVE: CostSummary = {
  ...OK,
  tags: (OK.tags ?? []).map((tag) => ({ ...tag, status: 'inactive', what_to_do: API_ACTIVATE })),
  allocation: {
    agent: { tag_key: 'agent-id', ...noFigure },
    tenant: { tag_key: 'tenant-id', ...noFigure },
    application: { tag_key: 'application-id', ...noFigure },
    cost_centre: { tag_key: 'cost-centre', ...noFigure },
  },
  by_agent: [],
  by_tenant: [],
  by_application: [],
  by_cost_centre: [],
  budgets: [{ name: 'agenticai-nonprod-retail', account_alias: 'workstream-one', tenant_id: 'retail', environment: 'nonprod', state: 'not_found', note: API_BUDGET_NOT_FOUND }],
};

const tile = (summary: CostSummary, key: string) => costTiles(summary).find((entry) => entry.key === key)!;

/**
 * The text of a rendered view: its markup without the tags, as one line. The ampersand is put back
 * last: put back earlier, a text that itself reads "&lt;" (drawn as "&amp;lt;") would become "<".
 */
function textOf(markup: string): string {
  return markup
    .replace(/<[^>]+>/g, ' ')
    .replace(/&#x27;/g, "'")
    .replace(/&quot;/g, '"')
    .replace(/&lt;/g, '<')
    .replace(/&amp;/g, '&')
    .replace(/\s+/g, ' ')
    .replace(/ ([.,:;])/g, '$1')
    .trim();
}

const drawnSummary = (summary: CostSummary) =>
  renderToStaticMarkup(createElement(MemoryRouter, null, createElement(CostSummaryView, { summary, onRetry: () => undefined })));
const drawnAgent = (cost: AgentCost) => renderToStaticMarkup(createElement(BilledCostBody, { view: agentCostView(cost) }));

describe('an amount', () => {
  it('reads as US dollars with two decimals', () => {
    expect(money(1234.5)).toBe('$1,234.50');
    expect(money(80)).toBe('$80.00');
    expect(money(0.129)).toBe('$0.13');
    expect(money(-3.2)).toBe('-$3.20');
    // The API sends six decimal places.
    expect(money(600.254999)).toBe('$600.25');
  });

  it('is null when it was not sent, so that the caller says why: never an amount of zero', () => {
    for (const missing of [null, undefined, Number.NaN, Number.POSITIVE_INFINITY, '12.5', {}]) {
      expect(money(missing)).toBeNull();
      expect(moneyOrNot(missing)).toBe(NOT_AVAILABLE);
      expect(moneyOrNot(missing)).not.toContain('$');
    }
    expect(NOT_AVAILABLE).toBe('Not available');
  });

  it('shows a zero that was sent as a zero', () => {
    // The twin of the rule above: zero is an amount that was read.
    expect(money(0)).toBe('$0.00');
    expect(moneyOrNot(0)).toBe('$0.00');
  });

  it('does not round an amount that is not zero down to zero', () => {
    expect(money(0.004)).toBe('less than $0.01');
    expect(money(0.000001)).toBe('less than $0.01');
    expect(money(-0.004)).toBe('a credit of less than $0.01');
    // From half a cent on it rounds to a cent.
    expect(money(0.005)).toBe('$0.01');
  });

  it('names another currency by its code instead of calling it dollars', () => {
    expect(money(12.5, 'eur')).toBe('12.50 EUR');
    expect(money(0.001, 'EUR')).toBe('less than 0.01 EUR');
    expect(money(12.5, '')).toBe('$12.50');
    expect(money(12.5, 'USD')).toBe('$12.50');
  });

  it('gives a percentage with at most one decimal, or nothing', () => {
    expect(percent(66.66)).toBe('66.7%');
    expect(percent(75)).toBe('75%');
    expect(percent(0)).toBe('0%');
    expect(percent(null)).toBeNull();
    expect(percent(undefined)).toBeNull();
  });
});

describe('an account id', () => {
  it('reads as its last four digits, however it was masked', () => {
    // The API masks with asterisks; the portal shows four dots everywhere.
    expect(maskedAccount('********3333')).toBe('••••3333');
    expect(maskedAccount('••••3333')).toBe('••••3333');
    // A full id is never shown, should one arrive.
    expect(maskedAccount(ACCOUNT)).toBe('••••3333');
    for (const none of ['', null, undefined, 12]) expect(maskedAccount(none)).toBe('');
  });
});

describe('the state of the cost overview', () => {
  it('knows five states, and no other word', () => {
    for (const state of ['ok', 'stale', 'disabled', 'never_collected', 'snapshot_unreadable']) expect(costState(state)).toBe(state);
    expect(costState(' OK ')).toBe('ok');
    for (const other of ['fresh', 'partial', '', null, undefined, 3]) expect(costState(other)).toBeNull();
  });

  it('disabled: says that cost is not collected here, how it is switched on, and that nothing is estimated', () => {
    const notice = summaryNotice({ state: 'disabled', detail: 'Billed cost is not switched on in this deployment.' })!;
    expect(notice.title).toBe('Billed cost is not collected in this deployment');
    expect(notice.title).toBe(COST_DISABLED_TITLE);
    // The API's sentence first, then what an operator does about it, then where the figures would come from.
    expect(notice.lines).toEqual(['Billed cost is not switched on in this deployment.', COST_DISABLED_BODY, COST_SOURCE_NOTE]);
    expect(COST_DISABLED_BODY).toBe(
      'There is no figure to show, and none is estimated. An operator switches the cost collector on when the portal is deployed (agenticai/portalCost), for the cells whose accounts granted it a cost reader role.',
    );
    // An answer without a sentence still says it.
    expect(summaryNotice({ state: 'disabled' })!.lines).toEqual([COST_DISABLED_BODY, COST_SOURCE_NOTE]);
    // No warning beside it: there is no figure to warn about.
    expect(summaryWarning({ state: 'disabled' })).toBeNull();
  });

  it('never_collected: says that the collector has not run yet: the API’s sentence, else its own with the interval', () => {
    const sent = 'The cost collector has not stored a snapshot yet. It runs on a schedule, and the first figures appear after its first run.';
    expect(summaryNotice({ state: 'never_collected', detail: sent })).toEqual({ title: COST_NEVER_TITLE, lines: [sent, COST_SOURCE_NOTE] });
    expect(COST_NEVER_TITLE).toBe('No cost has been collected yet');
    expect(summaryNotice({ state: 'never_collected', interval_hours: 12 })!.lines[0]).toBe(
      'The collector has not completed a run yet. It runs every 12 hours, and the first figures appear after its first run.',
    );
    expect(summaryNotice({ state: 'never_collected', interval_hours: 1 })!.lines[0]).toContain('It runs every hour,');
    // Without an interval nothing is made up.
    for (const interval of [null, undefined, 0, -6]) {
      expect(summaryNotice({ state: 'never_collected', interval_hours: interval })!.lines[0]).toBe(
        'The collector has not completed a run yet. It runs on a schedule, and the first figures appear after its first run.',
      );
    }
  });

  it('snapshot_unreadable: says that what is stored could not be read, with the API’s error code, and that asking again reads again', () => {
    const notice = summaryNotice({ state: 'snapshot_unreadable', detail: 'The stored cost snapshot could not be read (AccessDeniedException).' })!;
    expect(notice).toEqual({ title: COST_UNREADABLE_TITLE, lines: ['The stored cost snapshot could not be read (AccessDeniedException).', COST_UNREADABLE_RETRY], retry: true });
    expect(COST_UNREADABLE_TITLE).toBe('The stored cost could not be read');
    expect(summaryNotice({ state: 'snapshot_unreadable' })!.lines[0]).toBe(COST_UNREADABLE_FALLBACK);
    expect(COST_UNREADABLE_RETRY).toBe('Nothing is kept of a read that failed, so asking again reads the snapshot again.');
    // The twin: the two states in which asking again changes nothing offer no Retry.
    expect(summaryNotice({ state: 'disabled' })!.retry).toBeUndefined();
    expect(summaryNotice({ state: 'never_collected' })!.retry).toBeUndefined();
  });

  it('ok: has figures to show, so no notice stands in for them and nothing is warned about', () => {
    expect(summaryNotice(OK)).toBeNull();
    expect(summaryWarning(OK)).toBeNull();
  });

  it('stale: keeps the figures and says that they can be out of date: the API’s sentence, else its own', () => {
    const sent = 'The last collection finished more than 24 hours ago, which is twice the collector’s interval, so the figures can be out of date.';
    const stale = { ...OK, state: 'stale', detail: sent };
    expect(summaryNotice(stale)).toBeNull();
    expect(summaryWarning(stale)).toBe(sent);
    expect(summaryWarning({ ...OK, state: 'stale' })).toBe(
      'The last collection finished 2026-11-30T00:10:00Z. That is more than twice the collector’s interval (it runs every 12 hours), so the figures can be out of date.',
    );
    expect(summaryWarning({ ...OK, state: 'stale' }, (iso) => `on ${iso.slice(0, 10)}`)).toContain('The last collection finished on 2026-11-30.');
    expect(summaryWarning({ state: 'stale', collected_at: null, interval_hours: null })).toBe(
      'When the last collection finished is not known. That is more than twice the collector’s interval, so the figures can be out of date.',
    );
  });

  it('a state this build does not know: is said to be not known, and is never read as ok', () => {
    expect(summaryNotice({ state: 'partial' })).toBeNull();
    expect(summaryWarning({ state: 'partial' })).toBe(
      'The API described the state of the cost data with a word this portal does not know (partial). What follows is shown as it was sent.',
    );
    expect(summaryWarning({ state: 'partial', detail: 'Some accounts are still being read' })).toBe(
      'The API described the state of the cost data with a word this portal does not know (partial). What follows is shown as it was sent. Some accounts are still being read.',
    );
    expect(summaryWarning({ state: '' })).toBe('The API did not say what state the cost data is in. What follows is shown as it was sent.');
  });

  it('says when the figures were collected and how often they are', () => {
    expect(collectionLine(OK)).toBe('Collected 2026-11-30T00:10:00Z. The collector runs every 12 hours.');
    expect(collectionLine({ collected_at: '2026-11-30T00:10:00Z', interval_hours: null })).toBe('Collected 2026-11-30T00:10:00Z.');
    expect(collectionLine({ collected_at: null, interval_hours: 6 })).toBe('When these figures were collected is not known. The collector runs every 6 hours.');
  });

  it('says how far the figures can lag behind: the API’s sentence, else its own', () => {
    expect(lagNote(OK)).toBe(API_LAG_NOTE);
    expect(lagNote({ lag_note: 'Figures lag by a day' })).toBe('Figures lag by a day.');
    for (const none of [{ lag_note: null }, { lag_note: '  ' }, {}, null, undefined]) expect(lagNote(none)).toBe(COST_LAG_NOTE);
    expect(COST_LAG_NOTE).toBe('AWS Cost Explorer data can be up to 24 hours behind, and the figures of the current month are an estimate.');
  });

  it('says what the amounts are and what is left out of them', () => {
    expect(countedLine(OK)).toBe('Unblended cost in USD. Not counted: credit, refund and tax.');
    expect(countedLine({ metric: 'AmortizedCost', currency: 'usd', excludes: ['Tax'] })).toBe('Amortized cost in USD. Not counted: tax.');
    expect(countedLine({ metric: 'SomethingElse', currency: null, excludes: [] })).toBe('SomethingElse.');
    expect(countedLine({})).toBe('Cost.');
  });

  it('shows the API’s notes once, and not the one that repeats the sentence of the state', () => {
    const stale = 'The last collection finished more than 24 hours ago, which is twice the collector’s interval, so the figures can be out of date.';
    // The API puts the sentence of a stale or unreadable snapshot among its notes too; the page says it once, as the warning.
    expect(summaryNotes({ detail: stale, warnings: [stale, 'The payer account could not be read (AccessDenied)', 'The payer account could not be read (AccessDenied)'] })).toEqual([
      'The payer account could not be read (AccessDenied).',
    ]);
    expect(summaryNotes(OK)).toEqual(['1 account(s) with a cost reader gave no figures, so their cost is in no total.']);
    for (const none of [{ warnings: null }, { warnings: [] }, {}]) expect(summaryNotes(none)).toEqual([]);
  });

  it('says that tag groups were cut when the answer says so and carries no note about it', () => {
    expect(summaryNotes({ truncated: true, warnings: [] })).toEqual([TRUNCATED_NOTE]);
    expect(TRUNCATED_NOTE).toBe(
      'More tag groups came back than the collector reads or keeps. The tagged cost of the groups that are not listed is in the rows named other.',
    );
    // The API's own note about it stands, and is not said twice.
    const sent = 'More tag groups came back than the collector reads or keeps. The totals are whole.';
    expect(summaryNotes({ truncated: true, warnings: [sent] })).toEqual([sent]);
    // The twin: an answer that was not cut says nothing of it.
    expect(summaryNotes({ truncated: false, warnings: [] })).toEqual([]);
  });
});

describe('cost allocation tags', () => {
  it('knows four statuses; any other word, a missing one included, is unknown and never active', () => {
    for (const status of ['active', 'inactive', 'not_seen', 'unknown']) expect(tagStatus(status)).toBe(status);
    expect(tagStatus('Active')).toBe('active');
    for (const other of ['enabled', 'on', 'constructor', '', null, undefined, true]) {
      expect(tagStatus(other)).toBe('unknown');
      expect(tagBadge(other).label).toBe(NOT_KNOWN);
    }
  });

  it('words each status, and shows only an active tag in the colour of one', () => {
    expect(tagBadge('active').label).toBe('Active');
    expect(tagBadge('inactive').label).toBe('Not active');
    expect(tagBadge('not_seen').label).toBe('Not seen by the payer account');
    expect(tagBadge('unknown').label).toBe('Not known');
    for (const status of ['inactive', 'not_seen', 'unknown', 'mystery']) expect(tagBadge(status).cls).not.toBe(tagBadge('active').cls);
  });

  it('says how the status is known', () => {
    expect(tagSourceText('payer')).toBe('Read from the payer account');
    expect(tagSourceText('inferred')).toBe('Inferred: cost with a value of this tag came back');
    expect(tagSourceText('none')).toBe('Not determined: the payer account was not read, and no cost with a value of this tag came back');
    for (const other of ['guess', '', null, undefined]) expect(tagSourceText(other)).toBe('Not said');
  });

  it('says what to do about a tag that is not active: the API’s sentence, else one of its own for the status', () => {
    const rows = tagRows([
      { key: 'agent-id', status: 'active', source: 'payer', what_to_do: null },
      { key: 'tenant-id', status: 'inactive', source: 'payer', what_to_do: null },
      { key: 'application-id', status: 'not_seen', source: 'payer' },
      { key: 'cost-centre', status: 'unknown', source: 'none' },
      { key: 'project', status: 'inactive', source: 'payer', what_to_do: 'Ask the billing team to activate it' },
    ]);
    expect(rows.map((row) => [row.key, row.badge.label, row.toDo])).toEqual([
      ['agent-id', 'Active', null],
      ['tenant-id', 'Not active', ACTIVATE_TAG_NOTE],
      ['application-id', 'Not seen by the payer account', TAG_NOT_SEEN_NOTE],
      ['cost-centre', 'Not known', TAG_UNKNOWN_NOTE],
      ['project', 'Not active', 'Ask the billing team to activate it.'],
    ]);
    // The fallback for an inactive tag is the sentence the API itself sends.
    expect(ACTIVATE_TAG_NOTE).toBe(API_ACTIVATE);
    expect(TAG_UNKNOWN_NOTE).toContain('Either the tag is not activated in the payer account or nothing that carries it has been billed yet.');
    expect(TAG_NOT_SEEN_NOTE).toContain('a key can take up to 24 hours to appear there');
  });

  it('asks nothing of an operator for a tag that is active, whatever the API sends beside it', () => {
    expect(tagRows([{ key: 'agent-id', status: 'active', source: 'inferred', what_to_do: 'Activate it' }])[0].toDo).toBeNull();
  });

  it('says since which day a tag is active, when the payer account says', () => {
    const [row] = tagRows([{ key: 'agent-id', status: 'active', source: 'payer', active_since: '2026-11-20T09:30:00Z', grouped: true }]);
    expect(row.notes).toEqual(['Active since 2026-11-20.']);
    // Not for a tag that is not active, and not without a date.
    expect(tagRows([{ key: 'agent-id', status: 'inactive', active_since: '2026-11-20T09:30:00Z' }])[0].notes).toEqual([]);
    expect(tagRows([{ key: 'agent-id', status: 'active', active_since: null }])[0].notes).toEqual([]);
  });

  it('says of a tag that is reported with its status only that no figure is grouped by it', () => {
    const rows = tagRows(OK.tags);
    expect(rows.map((row) => row.key)).toEqual(['agent-id', 'tenant-id', 'application-id', 'cost-centre', 'environment']);
    expect(rows[4].notes).toEqual([TAG_STATUS_ONLY_NOTE]);
    expect(TAG_STATUS_ONLY_NOTE).toBe('No figure is grouped by this tag: only its status is reported.');
    // The twin: the four tags that cost is grouped by carry no such note, nor does an answer that does not say.
    for (const row of rows.slice(0, 4)) expect(row.notes).toEqual([]);
    expect(tagRows([{ key: 'environment', status: 'active' }])[0].notes).toEqual([]);
    // Where the API's own sentence for such a tag says it, it is said once.
    const sent = 'No figure is grouped by this tag, so its status is known only from the payer account. Deploy the billing tag reader there to read it.';
    expect(tagRows([{ key: 'environment', status: 'unknown', source: 'none', what_to_do: sent, grouped: false }])[0]).toMatchObject({ toDo: sent, notes: [] });
  });

  it('lists no row for an answer without tags, and names a tag that carries no key', () => {
    for (const none of [null, undefined, []]) expect(tagRows(none)).toEqual([]);
    expect(tagRows([{ key: '', status: 'active' }])[0].key).toBe('Tag not named');
  });

  it('finds the status of a key, and tells a key that is not listed from one whose status is unknown', () => {
    expect(statusOfTag(OK.tags, 'agent-id')).toBe('active');
    expect(statusOfTag(INACTIVE.tags, 'agent-id')).toBe('inactive');
    expect(statusOfTag([{ key: 'agent-id', status: 'weird' }], 'agent-id')).toBe('unknown');
    expect(statusOfTag(OK.tags, 'project')).toBeNull();
    expect(statusOfTag(null, 'agent-id')).toBeNull();
  });

  it('says why no cost is attributed by a tag, for each status that gives none', () => {
    expect(tagUnavailableReason('agent-id', 'active')).toBeNull();
    expect(tagUnavailableReason('agent-id', 'inactive')).toBe('The agent-id tag is not an active cost allocation tag, so no cost is attributed by it.');
    expect(tagUnavailableReason('tenant-id', 'not_seen')).toBe('The payer account has not seen the tenant-id tag yet, so no cost is attributed by it.');
    expect(tagUnavailableReason('cost-centre', 'unknown')).toBe('Whether the cost-centre tag is an active cost allocation tag is not known, so no cost is attributed by it.');
  });
});

describe('the four figures of the month', () => {
  it('shows the month to date, what is allocated to an agent, what is not, and the coverage', () => {
    expect(costTiles(OK).map((entry) => [entry.key, entry.heading, entry.figure, entry.available])).toEqual([
      ['total', 'Month to date (2026-11)', '$1,200.50', true],
      ['allocated', 'Allocated to an agent', '$800.25', true],
      ['unallocated', 'Unallocated', '$400.25', true],
      ['coverage', 'Coverage', '66.7%', true],
    ]);
    expect(tile(OK, 'total').lines).toEqual(['The sum of the 2 accounts that were read. 1 account gave no figure and is not in it.', 'Previous month (2026-10): $2,385.75.']);
    expect(tile(OK, 'allocated').lines).toEqual(['Cost of the month that carries a value of the agent-id tag.']);
    expect(tile(OK, 'unallocated').lines).toEqual(['Cost of the month that carries no value of the agent-id tag.']);
    expect(tile(OK, 'coverage').lines).toEqual(['Allocated cost as a share of the month to date.', COVERAGE_NOTE]);
    expect(COVERAGE_NOTE).toContain('100 percent is not the target');
  });

  it('tag not active: says "Not available" with the reason in place of the three figures, and keeps the total', () => {
    const tiles = costTiles(INACTIVE);
    expect(tiles.map((entry) => [entry.key, entry.figure, entry.available])).toEqual([
      ['total', '$1,200.50', true],
      ['allocated', NOT_AVAILABLE, false],
      ['unallocated', NOT_AVAILABLE, false],
      ['coverage', NOT_AVAILABLE, false],
    ]);
    for (const key of ['allocated', 'unallocated', 'coverage']) {
      expect(tile(INACTIVE, key).lines).toEqual(['The agent-id tag is not an active cost allocation tag, so no cost is attributed by it.']);
    }
  });

  it('tag status unknown, and tag not seen: each says its own reason', () => {
    const unknown = withTag(INACTIVE, 'agent-id', 'unknown', 'none');
    expect(tile(unknown, 'allocated').lines).toEqual(['Whether the agent-id tag is an active cost allocation tag is not known, so no cost is attributed by it.']);
    const notSeen = withTag(INACTIVE, 'agent-id', 'not_seen');
    expect(tile(notSeen, 'coverage').lines).toEqual(['The payer account has not seen the agent-id tag yet, so no cost is attributed by it.']);
    // A status word this build does not know is not read as active.
    const odd = withTag(INACTIVE, 'agent-id', 'activating');
    expect(tile(odd, 'allocated').figure).toBe(NOT_AVAILABLE);
  });

  it('tag active and no figure collected: says that, and not that the tag is inactive', () => {
    // What the API sends when no account could be read: the tags are active, and no split has a figure.
    const none = { ...OK, allocation: { ...OK.allocation, agent: { tag_key: 'agent-id', ...noFigure } } };
    expect(tile(none, 'allocated').figure).toBe(NOT_AVAILABLE);
    expect(tile(none, 'allocated').lines).toEqual(['The agent-id tag is active, and no figure was collected for it.']);
  });

  it('does not show a figure for a split the API calls available beside a tag it lists as not active', () => {
    // An answer that contradicts itself is read on the cautious side.
    const contradiction = withTag(OK, 'agent-id', 'inactive');
    expect(tile(contradiction, 'allocated').figure).toBe(NOT_AVAILABLE);
    expect(tile(contradiction, 'allocated').lines[0]).toContain('is not an active cost allocation tag');
    // The twin: the same answer with the tag active shows the figure.
    expect(tile(OK, 'allocated').figure).toBe('$800.25');
  });

  it('takes the API’s word that a split has figures when the answer lists no tag at all', () => {
    expect(tile({ ...OK, tags: null }, 'allocated').figure).toBe('$800.25');
    expect(tile({ ...OK, tags: [] }, 'coverage').figure).toBe('66.7%');
  });

  it('against an answer that does not say whether a split has figures, shows them only for an active tag with an amount', () => {
    const unsaid = (allocated: number | null): CostSummary => ({ ...OK, allocation: { agent: { tag_key: 'agent-id', allocated_usd: allocated, unallocated_usd: 1, coverage_pct: 50 } } });
    expect(tile(unsaid(10), 'allocated').figure).toBe('$10.00');
    expect(tile(unsaid(null), 'allocated').figure).toBe(NOT_AVAILABLE);
    expect(tile(withTag(unsaid(10), 'agent-id', 'inactive'), 'allocated').figure).toBe(NOT_AVAILABLE);
    expect(tile({ ...unsaid(10), tags: [] }, 'allocated').figure).toBe(NOT_AVAILABLE);
    // No allocation at all: nothing is known, and nothing is shown as zero.
    expect(tile({ ...OK, allocation: null }, 'allocated').figure).toBe(NOT_AVAILABLE);
  });

  it('shows a zero that the API states: an active tag with nothing allocated is 0, not "Not available"', () => {
    const zero = { ...OK, allocation: { agent: { tag_key: 'agent-id', available: true, allocated_usd: 0, unallocated_usd: 1200.5, not_read_usd: 0, coverage_pct: 0 } } };
    expect(tile(zero, 'allocated').figure).toBe('$0.00');
    expect(tile(zero, 'coverage').figure).toBe('0%');
    expect(tile(zero, 'allocated').available).toBe(true);
  });

  it('says what is in tag groups that were not read, beside the unallocated figure it is not part of', () => {
    const cut = { ...OK, allocation: { agent: { tag_key: 'agent-id', available: true, allocated_usd: 800.25, unallocated_usd: 300.25, not_read_usd: 100, coverage_pct: 66.7 } } };
    expect(tile(cut, 'unallocated').lines).toEqual([
      'Cost of the month that carries no value of the agent-id tag.',
      'A further $100.00 is in tag groups that were not read, so it is not known whether it carries a value.',
    ]);
    expect(notReadLine({ not_read_usd: 100 })).toBe('A further $100.00 is in tag groups that were not read, so it is not known whether it carries a value.');
    // The twin: when every group was read, or the API does not say, nothing is added.
    expect(tile(OK, 'unallocated').lines).toHaveLength(1);
    for (const none of [{ not_read_usd: 0 }, { not_read_usd: null }, {}, null, undefined]) expect(notReadLine(none)).toBeNull();
    // And never beside a split that has no figure.
    const inactive = { ...INACTIVE, allocation: { agent: { tag_key: 'agent-id', ...noFigure, not_read_usd: 100 } } };
    expect(tile(inactive, 'unallocated').lines.join(' ')).not.toContain('$');
  });

  it('says "Not available" for a total that was not sent, and for a previous month that was not', () => {
    const none = { ...OK, totals: { month_to_date_usd: null, previous_month_usd: null }, month: null, previous_month: null };
    expect(tile(none, 'total')).toMatchObject({ heading: 'Month to date', figure: NOT_AVAILABLE, available: false });
    expect(tile(none, 'total').lines[1]).toBe('Previous month: not available.');
    expect(tile({ ...OK, totals: null }, 'total').figure).toBe(NOT_AVAILABLE);
  });

  it('says how many accounts the total is the sum of', () => {
    const accounts = (states: string[]) => ({ ...OK, accounts: states.map((state, i) => ({ account_alias: `a${i}`, state })) });
    expect(tile(accounts(['ok']), 'total').lines[0]).toBe('The one account that was read.');
    expect(tile(accounts(['ok', 'ok', 'ok']), 'total').lines[0]).toBe('The sum of the 3 accounts that were read.');
    expect(tile(accounts(['ok', 'error', 'not_reached']), 'total').lines[0]).toBe('The one account that was read. 2 accounts gave no figure and are not in it.');
    expect(tile(accounts(['role_missing']), 'total').lines[0]).toBe('The one account gave no figure.');
    expect(tile(accounts(['role_missing', 'not_collected']), 'total').lines[0]).toBe('None of the 2 accounts gave a figure.');
    expect(tile(accounts([]), 'total').lines[0]).toBe('No account was read.');
    expect(tile({ ...OK, accounts: null }, 'total').lines[0]).toBe('No account was read.');
  });

  it('never shows an amount of zero where nothing is known', () => {
    const nothing: CostSummary = { state: 'ok' };
    for (const entry of costTiles(nothing)) {
      expect(entry.figure).toBe(NOT_AVAILABLE);
      expect(entry.available).toBe(false);
      expect(`${entry.figure} ${entry.lines.join(' ')}`).not.toMatch(/\$|0%/);
    }
  });
});

describe('the cost by tag', () => {
  it('offers four splits, each under the key of its tag', () => {
    expect(DIMENSIONS.map((entry) => [entry.id, entry.label, entry.tagKey])).toEqual([
      ['agent', 'By agent', 'agent-id'],
      ['tenant', 'By tenant', 'tenant-id'],
      ['application', 'By application', 'application-id'],
      ['cost_centre', 'By cost centre', 'cost-centre'],
    ]);
    for (const entry of DIMENSIONS) expect(dimensionView(OK, entry.id).tagKey).toBe(entry.tagKey);
  });

  it('by agent: lists each value with its tenant tag, its account and both months, and links the ones the inventory knows', () => {
    const view = dimensionView(OK, 'agent');
    expect(view.available).toBe(true);
    expect(view.reason).toBeNull();
    expect(view.split).toBe('Allocated $800.25, unallocated $400.25, coverage 66.7%.');
    expect(view.rows.map((row) => [row.value, row.agentRef, row.tenant, row.account, row.monthToDate, row.previousMonth])).toEqual([
      ['travel-agent', 'recAlpha0001', 'travel', 'workstream-one', '$600.25', '$1,500.00'],
      // No tenant tag and no agent of the inventory: each is said, none is made up. A zero that was read is a zero.
      ['retail-agent', null, NO_VALUE, 'workstream-one', '$200.00', '$0.00'],
    ]);
    expect(view.empty).toBeNull();
    expect(view.note).toBeNull();
  });

  it('by agent: names the row that stands for the groups that are not listed, and links it to no agent', () => {
    const folded = { agent_tag: 'other', tenant_tag: null, account_alias: 'workstream-one', agent_ref: 'recAlpha0001', month_to_date_usd: 12.5, previous_month_usd: 30, folded: true };
    const view = dimensionView({ ...OK, by_agent: [...(OK.by_agent ?? []), folded] }, 'agent');
    expect(view.rows[2]).toMatchObject({ value: OTHER_ROW, agentRef: null, tenant: 'Not listed', account: 'workstream-one', monthToDate: '$12.50' });
    expect(OTHER_ROW).toBe('Other: the tagged cost of the groups that are not listed');
    // The twin: an agent whose tag is the word "other" is an agent, and keeps its link.
    const named = dimensionView({ ...OK, by_agent: [{ ...folded, folded: false }] }, 'agent');
    expect(named.rows[0]).toMatchObject({ value: 'other', agentRef: 'recAlpha0001', tenant: NO_VALUE });
    // The other splits name the row the same way.
    const tenants = dimensionView({ ...OK, by_tenant: [{ value: 'other', month_to_date_usd: 1, previous_month_usd: 2, folded: true }] }, 'tenant');
    expect(tenants.rows[0].value).toBe(OTHER_ROW);
  });

  it('by tenant and by cost centre: lists the values, and says so when no cost carries one', () => {
    const tenant = dimensionView(OK, 'tenant');
    expect(tenant.rows.map((row) => [row.value, row.agentRef, row.tenant, row.account, row.monthToDate])).toEqual([
      ['travel', null, null, null, '$600.25'],
      ['retail', null, null, null, '$299.75'],
    ]);
    const centre = dimensionView(OK, 'cost_centre');
    expect(centre.available).toBe(true);
    expect(centre.rows).toEqual([]);
    expect(centre.empty).toBe('No cost of the two months carries a value of the cost-centre tag.');
    expect(centre.split).toBe('Allocated $0.00, unallocated $1,200.50, coverage 0%.');
  });

  it('says in the sentence of a split what is in tag groups that were not read', () => {
    const cut = { ...OK, allocation: { ...OK.allocation, tenant: { tag_key: 'tenant-id', available: true, allocated_usd: 900, unallocated_usd: 200.5, not_read_usd: 100, coverage_pct: 75 } } };
    expect(dimensionView(cut, 'tenant').split).toBe(
      'Allocated $900.00, unallocated $200.50, coverage 75%. A further $100.00 is in tag groups that were not read, so it is not known whether it carries a value.',
    );
    // A coverage the API could not work out (a total that is not above zero) is said, not drawn as 0%.
    const noTotal = { ...OK, allocation: { ...OK.allocation, tenant: { tag_key: 'tenant-id', available: true, allocated_usd: 0, unallocated_usd: 0, not_read_usd: 0, coverage_pct: null } } };
    expect(dimensionView(noTotal, 'tenant').split).toBe('Allocated $0.00, unallocated $0.00, coverage not available.');
  });

  it('by application: says that the split is meant to look like the split by tenant', () => {
    expect(dimensionView(OK, 'application').note).toBe(APPLICATION_NOTE);
    expect(APPLICATION_NOTE).toBe('The blueprint sets the application-id tag to the tenant id, so this split is usually the same as the split by tenant.');
    for (const id of ['agent', 'tenant', 'cost_centre'] as const) expect(dimensionView(OK, id).note).toBeNull();
  });

  it('a split whose tag is not active: has no row and no figure, and says why', () => {
    for (const entry of DIMENSIONS) {
      const view = dimensionView(INACTIVE, entry.id);
      expect(view.available).toBe(false);
      expect(view.rows).toEqual([]);
      expect(view.split).toBeNull();
      expect(view.empty).toBeNull();
      expect(view.reason).toBe(`The ${entry.tagKey} tag is not an active cost allocation tag, so no cost is attributed by it.`);
    }
  });

  it('lists no row of a split that has no figure, even when rows were sent', () => {
    // Rows beside a tag that is not active would be the empty-value group, read as an agent's cost.
    const leaked = { ...INACTIVE, by_agent: [{ agent_tag: '', account_alias: 'workstream-one', month_to_date_usd: 1200.5, previous_month_usd: 2385.75 }] };
    expect(dimensionView(leaked, 'agent').rows).toEqual([]);
    // The twin: with the tag active the same row is listed, under words for its empty value.
    const active = { ...OK, by_agent: leaked.by_agent };
    expect(dimensionView(active, 'agent').rows.map((row) => [row.value, row.monthToDate])).toEqual([[NO_VALUE, '$1,200.50']]);
  });

  it('masks an account id in the account column', () => {
    const view = dimensionView({ ...OK, by_agent: [{ agent_tag: 'travel-agent', account_alias: ACCOUNT, month_to_date_usd: 1 }] }, 'agent');
    expect(view.rows[0].account).toBe('••••3333');
  });

  it('draws the value of a tag as it was sent: a tag of twelve digits is a label, not an account id (W5R-10)', () => {
    // Two cost centres whose codes have twelve digits and end in the same four. Masked as account
    // ids they both read "••••3456", and nobody could tell which cost centre a figure belongs to.
    const first = `${'1'.repeat(8)}3456`;
    const second = `${'2'.repeat(8)}3456`;
    const centres = dimensionView(
      { ...OK, by_cost_centre: [{ value: first, month_to_date_usd: 10, previous_month_usd: 20 }, { value: second, month_to_date_usd: 30, previous_month_usd: 40 }] },
      'cost_centre',
    );
    expect(centres.rows.map((row) => [row.value, row.monthToDate])).toEqual([[first, '$10.00'], [second, '$30.00']]);
    expect(new Set(centres.rows.map((row) => row.value)).size).toBe(2);
    // The same for the other splits, and for the tag of an agent.
    for (const [id, field] of [['tenant', 'by_tenant'], ['application', 'by_application']] as const) {
      expect(dimensionView({ ...OK, [field]: [{ value: first, month_to_date_usd: 1 }] }, id).rows[0].value).toBe(first);
    }
    const agents = dimensionView({ ...OK, by_agent: [{ agent_tag: `agent-${first}`, tenant_tag: second, account_alias: ACCOUNT, month_to_date_usd: 1 }] }, 'agent');
    expect(agents.rows[0]).toMatchObject({ value: `agent-${first}`, tenant: second });
    // Twin: the account column beside them is still masked.
    expect(agents.rows[0].account).toBe('••••3333');
  });
});

describe('the accounts', () => {
  it('lists each account with its cells, its state in words, when it was read and both months', () => {
    expect(accountRows(OK).map((row) => [row.account, row.cells, row.badge.label, row.detail, row.readAt, row.monthToDate, row.previousMonth])).toEqual([
      ['workstream-one (••••3333)', 'retail/retail-agent/nonprod, travel/travel-agent/nonprod', 'Read', null, 'Read 2026-11-30T00:09:40Z.', '$1,120.50', '$2,310.25'],
      ['platform (••••2222)', 'Not said', 'Read', null, 'Read 2026-11-30T00:09:55Z.', '$80.00', '$75.50'],
      [
        'workstream-three (••••5555)',
        'claims/claims-agent/nonprod',
        'Cost reader not usable',
        // The API's own sentence, which carries the error code.
        'The cost reader role of this account could not be assumed (AccessDenied). Either the account has not deployed the role, or the role does not trust this portal’s collector with the external id it presents.',
        'Read 2026-11-30T00:09:58Z.',
        NOT_AVAILABLE,
        NOT_AVAILABLE,
      ],
    ]);
    expect(accountRows(OK, (iso) => iso.slice(11, 16))[0].readAt).toBe('Read 00:09.');
  });

  const stateOf = (state: string, extra: Record<string, unknown> = {}) => accountRows({ accounts: [{ account_alias: 'a', state, ...extra }] })[0];

  it('role_missing: says that the cost reader role could not be assumed', () => {
    expect(stateOf('role_missing').badge.label).toBe('Cost reader not usable');
    expect(stateOf('role_missing').detail).toBe(
      'The collector could not assume the cost reader role of this account. The account has not deployed the role, or the role does not trust this portal’s collector.',
    );
  });

  it('cost_explorer_denied: names every cause, because the refusal does not say which', () => {
    expect(stateOf('cost_explorer_denied').badge.label).toBe('Refused by AWS Cost Explorer');
    expect(stateOf('cost_explorer_denied').detail).toBe(
      'The role was assumed and AWS Cost Explorer refused the read. The refusal does not say why: the role lacks the permission, AWS Cost Explorer is not enabled for the account, or the payer account does not let member accounts read it.',
    );
  });

  it('data_unavailable: says what AWS Cost Explorer answered, and no more', () => {
    expect(stateOf('data_unavailable').badge.label).toBe('No data available');
    expect(stateOf('data_unavailable').detail).toBe('AWS Cost Explorer answered that the data of this account is unavailable.');
  });

  it('error: shows the error code, labelled as one', () => {
    expect(stateOf('error', { error_code: 'ThrottlingException' })).toMatchObject({ badge: { label: 'Not readable' }, detail: 'Error code: ThrottlingException.' });
    expect(stateOf('error').detail).toBe('The cost of this account could not be read.');
  });

  it('not_reached: says that the run ended before it came to the account', () => {
    expect(stateOf('not_reached').badge.label).toBe('Not reached by the last run');
    expect(stateOf('not_reached').detail).toBe('The collector’s run ended before it came to this account. The next run reads it.');
  });

  it('not_collected: says that no run has read the account yet', () => {
    expect(stateOf('not_collected').badge.label).toBe('Not collected yet');
    expect(stateOf('not_collected').detail).toBe('The collector has not read this account yet. It reads it at its next run.');
  });

  it('shows the API’s sentence in place of its own, for every state that gives no figure', () => {
    for (const state of ['role_missing', 'cost_explorer_denied', 'data_unavailable', 'error', 'not_reached', 'not_collected', 'partial']) {
      expect(stateOf(state, { detail: `The API says why for account ${ACCOUNT}`, error_code: 'Code' }).detail).toBe('The API says why for account ••••3333.');
    }
    // An account that was read carries no reason, whatever is sent beside it.
    expect(stateOf('ok', { detail: 'Not shown' }).detail).toBeNull();
  });

  it('a state this build does not know: reads "Not known", never "Read"', () => {
    for (const state of ['partial', '', 'constructor']) {
      expect(stateOf(state).badge.label).toBe(NOT_KNOWN);
      expect(stateOf(state).detail).toBe('The API gave a state this portal does not know.');
      expect(stateOf(state).badge.cls).not.toBe(stateOf('ok').badge.cls);
    }
  });

  it('shows no amount beside an account that was not read, even when one was sent', () => {
    for (const state of ['role_missing', 'cost_explorer_denied', 'data_unavailable', 'error', 'not_reached', 'not_collected', 'partial']) {
      const row = stateOf(state, { month_to_date_usd: 0, previous_month_usd: 12 });
      expect([row.monthToDate, row.previousMonth]).toEqual([NOT_AVAILABLE, NOT_AVAILABLE]);
    }
    // The twin: an account that was read shows what was sent, a zero included, and says when nothing was.
    expect(stateOf('ok', { month_to_date_usd: 0, previous_month_usd: 12 })).toMatchObject({ monthToDate: '$0.00', previousMonth: '$12.00' });
    expect(stateOf('ok')).toMatchObject({ monthToDate: NOT_AVAILABLE, previousMonth: NOT_AVAILABLE, readAt: null });
  });

  it('never shows an account id in full, and names an account that carries no name', () => {
    expect(accountRows({ accounts: [{ account: ACCOUNT, state: 'ok' }] })[0].account).toBe('••••3333');
    expect(accountRows({ accounts: [{ account_alias: 'one', account: ACCOUNT, state: 'ok' }] })[0].account).toBe('one (••••3333)');
    // The alias the API makes for an account without one repeats the four digits: they are said once.
    expect(accountRows({ accounts: [{ account_alias: 'account-3333', account: '********3333', state: 'ok' }] })[0].account).toBe('account-3333');
    expect(accountRows({ accounts: [{ state: 'ok' }] })[0]).toMatchObject({ account: 'Account not named', cells: 'Not said' });
    expect(accountRows({ accounts: null })).toEqual([]);
  });

  it('names the configured accounts from which nothing is collected', () => {
    expect(withoutCostReaderLine(['workstream-two'])).toBe('No cost is collected from workstream-two: the account has no cost reader role.');
    expect(withoutCostReaderLine(['a', 'b', 'c'])).toBe('No cost is collected from a, b and c: these accounts have no cost reader role.');
    for (const none of [[], null, undefined]) expect(withoutCostReaderLine(none)).toBeNull();
  });
});

describe('the budgets', () => {
  it('ok: shows the limit, what was spent, the forecast and the share used, and what the budget counts', () => {
    expect(budgetRows(OK)).toEqual([
      {
        key: 'agenticai-nonprod-retail/0',
        name: 'agenticai-nonprod-retail',
        account: 'workstream-one',
        tenant: 'retail (nonprod)',
        badge: { label: 'Read', cls: 'bg-blue-50 text-blue-800' },
        limit: '$500.00',
        actual: '$120.50',
        forecast: '$260.00',
        used: '24.1%',
        notes: ['It counts cost that carries the application-id tag.'],
      },
    ]);
  });

  it('shows the API’s note, for a budget that filters on a tag that is not active', () => {
    const note = 'The budget filters on a tag that is not an active cost allocation tag, so AWS Budgets counts no spend against it.';
    const row = budgetRows({ budgets: [{ ...BUDGET, filter_tag_status: 'inactive', actual_usd: 0, used_pct: 0, note }] })[0];
    expect(row.notes).toEqual(['It counts cost that carries the application-id tag.', note]);
    // What AWS Budgets counted is shown as it was sent, beside the note that says why it is zero.
    expect(row.actual).toBe('$0.00');
  });

  const stateOf = (state: string, extra: Partial<CostBudget> = {}) => budgetRows({ budgets: [{ ...BUDGET, state, ...extra }] })[0];

  it('not_found: says that no such budget exists, and when one is created: the API’s sentence, else its own', () => {
    expect(stateOf('not_found', { note: API_BUDGET_NOT_FOUND }).notes).toEqual([API_BUDGET_NOT_FOUND]);
    expect(stateOf('not_found').badge.label).toBe('No such budget');
    expect(stateOf('not_found').notes).toEqual([`No budget named agenticai-nonprod-retail exists in the account. ${BUDGET_NOT_FOUND_NOTE}`]);
    expect(BUDGET_NOT_FOUND_NOTE).toBe('The blueprint creates the budget of a cell only when the cell is deployed with a notification address.');
  });

  it('not_permitted: says that the cost reader role may not read it, with the error code', () => {
    expect(stateOf('not_permitted').badge.label).toBe('Not permitted');
    expect(stateOf('not_permitted').notes).toEqual(['The cost reader role may not read the budget agenticai-nonprod-retail.']);
    expect(stateOf('not_permitted', { error_code: 'AccessDeniedException' }).notes).toEqual(['The cost reader role may not read the budget agenticai-nonprod-retail (AccessDeniedException).']);
    expect(stateOf('not_permitted', { note: 'The cost reader role may not read this budget (AccessDeniedException).' }).notes).toEqual([
      'The cost reader role may not read this budget (AccessDeniedException).',
    ]);
  });

  it('error: says that it could not be read', () => {
    expect(stateOf('error').badge.label).toBe('Not readable');
    expect(stateOf('error').notes).toEqual(['The budget agenticai-nonprod-retail could not be read.']);
    expect(stateOf('error', { error_code: 'InternalErrorException' }).notes).toEqual(['The budget agenticai-nonprod-retail could not be read (InternalErrorException).']);
  });

  it('a state this build does not know: reads "Not known"', () => {
    expect(stateOf('pending').badge.label).toBe(NOT_KNOWN);
    expect(stateOf('pending').notes).toEqual(['The state of the budget agenticai-nonprod-retail is not known.']);
  });

  it('says of a budget that was not read only why: not what it would count', () => {
    for (const state of ['not_found', 'not_permitted', 'error', 'pending']) {
      expect(stateOf(state).notes).toHaveLength(1);
      expect(stateOf(state).notes[0]).not.toContain('It counts cost');
    }
  });

  it('shows no amount for a budget that was not read, even when amounts were sent', () => {
    for (const state of ['not_found', 'not_permitted', 'error', 'pending']) {
      const row = stateOf(state);
      expect([row.limit, row.actual, row.forecast, row.used]).toEqual([NOT_AVAILABLE, NOT_AVAILABLE, NOT_AVAILABLE, NOT_AVAILABLE]);
    }
    // The twin: a budget that was read says "Not available" only for what was not sent, as for one that is not in US dollars.
    const partial = budgetRows({ budgets: [{ name: 'b', state: 'ok', limit_usd: 100 }] })[0];
    expect([partial.limit, partial.actual, partial.forecast, partial.used]).toEqual(['$100.00', NOT_AVAILABLE, NOT_AVAILABLE, NOT_AVAILABLE]);
    expect(partial).toMatchObject({ account: 'Not named', tenant: 'Not said' });
    const notDollars = budgetRows({ budgets: [{ name: 'b', state: 'ok', tenant_id: 't', note: 'The budget is not in US dollars, so its figures are not shown.' }] })[0];
    expect(notDollars).toMatchObject({ limit: NOT_AVAILABLE, actual: NOT_AVAILABLE, tenant: 't', notes: ['The budget is not in US dollars, so its figures are not shown.'] });
  });

  it('reads as sentences on an agent’s page, as the budget of the cell', () => {
    // An agent has no budget of its own, and the card says whose it is.
    expect(budgetLines(BUDGET)).toEqual([
      'Budget of this agent’s cell (agenticai-nonprod-retail): $120.50 of $500.00 spent (24.1%). Forecast for the month: $260.00.',
      'It counts cost that carries the application-id tag.',
    ]);
    expect(budgetLines({ name: 'b', state: 'ok', limit_usd: 100 })).toEqual(['Budget of this agent’s cell (b): limit $100.00, spent not available.']);
    expect(budgetLines({ ...BUDGET, state: 'not_found', note: API_BUDGET_NOT_FOUND })).toEqual([API_BUDGET_NOT_FOUND]);
    for (const none of [null, undefined]) expect(budgetLines(none)).toEqual([]);
  });
});

describe('the tags on the Runtimes', () => {
  it('counts the Runtimes that carry each tag, and says how many could not be read', () => {
    expect(tagCoverageView(OK.resource_tag_coverage)).toEqual({
      summary: '3 Runtimes were read. 1 Runtime could not be read and is not counted.',
      rows: [
        { key: 'agent-id', tagged: '3', untagged: '0' },
        { key: 'tenant-id', tagged: '2', untagged: '1' },
        { key: 'application-id', tagged: '3', untagged: '0' },
        { key: 'cost-centre', tagged: '1', untagged: '2' },
        { key: 'environment', tagged: '3', untagged: '0' },
      ],
    });
    expect(tagCoverageView({ runtimes_readable: 1, runtimes_unreadable: 0, by_key: {} })!.summary).toBe('1 Runtime was read.');
  });

  it('lists no count per tag when no Runtime was read: every row would read zero', () => {
    const none = tagCoverageView({ runtimes_readable: 0, runtimes_unreadable: 2, by_key: { 'agent-id': { tagged: 0, untagged: 0 } } })!;
    expect(none.summary).toBe('0 Runtimes were read. 2 Runtimes could not be read and are not counted.');
    expect(none.rows).toEqual([]);
  });

  it('says "Not known" for a count that was not sent, never zero', () => {
    const view = tagCoverageView({ by_key: { 'agent-id': { tagged: 2 } } })!;
    expect(view.summary).toBe('How many Runtimes were read is not known.');
    expect(view.rows).toEqual([{ key: 'agent-id', tagged: '2', untagged: NOT_KNOWN }]);
  });

  it('is absent when the API sent nothing to count', () => {
    for (const none of [null, undefined, {}, { by_key: null }]) expect(tagCoverageView(none)).toBeNull();
  });

  it('says that a tag on a resource is not yet a cost figure', () => {
    expect(RESOURCE_TAGS_NOTE).toBe(
      'Counted from the tags on the Runtimes the portal reads, not from billing. A tag on a resource gives a cost figure only once its key is an active cost allocation tag in the payer account.',
    );
  });
});

describe('a refusal of the cost overview', () => {
  it('shows the API’s own sentence for a caller it does not answer, and where that caller finds the cost of an agent', () => {
    expect(roleRefusal({ status: 403, detail: 'The cost overview requires the finops or platform role' })).toEqual({
      title: COST_REFUSED_TITLE,
      lines: ['The cost overview requires the finops or platform role.', COST_REFUSED_POINTER],
    });
    // A caller who holds the role and reads by tenant is refused too, with another sentence.
    expect(roleRefusal({ status: 403, detail: 'The cost overview is of the whole fleet, and you read by tenant' })!.lines[0]).toBe(
      'The cost overview is of the whole fleet, and you read by tenant.',
    );
    // The title names no role: the second refusal is not about one.
    expect(COST_REFUSED_TITLE).toBe('The cost overview is not shown to you');
    expect(COST_REFUSED_POINTER).toBe('The billed cost of one agent is on the Cost tab of its page.');
  });

  it('is not what a refusal of the gateway or the firewall is, nor any other failure: those are failures, with Retry', () => {
    // The layers in front of the API answer 403 without a sentence of the API.
    expect(roleRefusal({ status: 403, detail: undefined })).toBeNull();
    expect(roleRefusal({ status: 403, detail: '' })).toBeNull();
    expect(roleRefusal({ status: 403, detail: [{ loc: ['query'], msg: 'x' }] })).toBeNull();
    expect(roleRefusal({ status: 404, detail: 'Not Found' })).toBeNull();
    expect(roleRefusal({ status: 500, detail: 'It failed' })).toBeNull();
    for (const none of [null, undefined, 'Forbidden', new Error('Network Error')]) expect(roleRefusal(none)).toBeNull();
  });
});

describe('the billed cost of one agent', () => {
  const PAIR = 'agent-id=travel-agent and tenant-id=travel';
  /** The sentence the API sends of what a figure covers (`BASIS` of its cost view). */
  const API_BASIS = `Billed cost (the unblended cost AWS Cost Explorer reports) of the resources in the account of this agent’s Runtime that carry ${PAIR}. Credits, refunds and tax are left out. What the agent uses in another account, such as an inference profile or a Tool Gateway in the Platform account, is not in this figure.`;
  const COST: AgentCost = {
    agent_id: 'recAlpha0001',
    state: 'ok',
    detail: `Billed cost that carries ${PAIR} in this account, as the collector last read it. 1 other Runtime(s) you are shown carry the same tags in this account, and the figure is of all of them.`,
    collected_at: '2026-11-30T00:09:40Z',
    stale: false,
    tag: { key: 'agent-id', value: 'travel-agent' },
    tenant_tag: { key: 'tenant-id', value: 'travel' },
    month: '2026-11',
    previous_month: '2026-10',
    month_to_date_usd: 600.25,
    previous_month_usd: 1500,
    daily: [
      { date: '2026-11-28', usd: 20.5 },
      { date: '2026-11-29', usd: 0 },
    ],
    budget: BUDGET,
    basis: API_BASIS,
    lag_note: API_LAG_NOTE,
    tag_shared_with: 1,
  };

  it('ok: shows both months with their names, what the API says of the figure, when it was collected and what it covers', () => {
    expect(agentCostView(COST)).toEqual({
      state: 'ok',
      figures: true,
      heading: '',
      // The API's sentence, which says that another Runtime carries the same tags.
      detail: COST.detail,
      monthLabel: 'Month to date (2026-11)',
      previousLabel: 'Previous month (2026-10)',
      monthToDate: '$600.25',
      previousMonth: '$1,500.00',
      // The sentences above already name the two tags, so they are not said a third time.
      tagLine: null,
      collected: 'Collected 2026-11-30T00:09:40Z.',
      stale: null,
      basis: API_BASIS,
      lag: API_LAG_NOTE,
      daily: [
        { date: '2026-11-28', amount: '$20.50' },
        // A day on which nothing was billed is a zero that was read.
        { date: '2026-11-29', amount: '$0.00' },
      ],
      budget: [
        'Budget of this agent’s cell (agenticai-nonprod-retail): $120.50 of $500.00 spent (24.1%). Forecast for the month: $260.00.',
        'It counts cost that carries the application-id tag.',
      ],
    });
  });

  it('ok: says what the figure covers in its own words when the API sends none, and "Not available" for an amount that was not sent', () => {
    const view = agentCostView({ state: 'ok', tag: { key: 'agent-id', value: 'travel-agent' }, month_to_date_usd: null });
    expect(view.figures).toBe(true);
    expect([view.monthLabel, view.previousLabel]).toEqual(['Month to date', 'Previous month']);
    expect([view.monthToDate, view.previousMonth]).toEqual([NOT_AVAILABLE, NOT_AVAILABLE]);
    expect(view.detail).toBe('');
    expect(view.basis).toBe('Billed cost of the resources that carry agent-id=travel-agent in the account of this agent’s Runtime. Credits, refunds and tax are left out.');
    expect(agentCostView({ state: 'ok' }).basis).toContain('that carry this agent’s agent-id tag in the account');
    expect(view.lag).toBe(COST_LAG_NOTE);
    expect(view.daily).toEqual([]);
    expect(view.collected).toBeNull();
  });

  it('ok and overdue: keeps the figure and says that it is from a collection that is overdue', () => {
    expect(agentCostView({ ...COST, stale: true }).stale).toBe(AGENT_COST_STALE_NOTE);
    expect(AGENT_COST_STALE_NOTE).toBe('This figure is from a collection that is overdue: it is older than twice the collector’s interval.');
    for (const fresh of [false, null, undefined]) expect(agentCostView({ ...COST, stale: fresh }).stale).toBeNull();
  });

  it('knows the thirteen states the API sends, and no other word', () => {
    const states = [
      'ok',
      'no_spend',
      'disabled',
      'never_collected',
      'snapshot_unreadable',
      'no_runtime',
      'runtime_not_read',
      'no_cost_reader',
      'account_unreadable',
      'not_attributable',
      'untagged',
      'tag_not_active',
      'tag_status_unknown',
    ];
    for (const state of states) expect(agentCostState(state)).toBe(state);
    for (const other of ['fine', '', null, undefined, 'constructor']) expect(agentCostState(other)).toBeNull();
  });

  it.each([
    ['disabled', 'Billed cost is not collected in this deployment', 'The portal shows billed cost only from a snapshot that a scheduled collector reads from AWS Cost Explorer, and this deployment has no collector.'],
    ['never_collected', 'No cost has been collected yet', 'The collector has not completed a run yet. A figure appears after its first run.'],
    ['snapshot_unreadable', 'The stored cost could not be read', 'The API could not read the snapshot its collector stored, so no figure is shown.'],
    ['no_runtime', 'No Runtime whose cost could be shown', 'This agent has no Runtime, so there are no tags to attribute billed cost by.'],
    [
      'runtime_not_read',
      'The tags of the Runtime are not known',
      'The Runtime of this agent could not be read. Billed cost is attributed by the tags of the Runtime, so none can be shown.',
    ],
    ['no_cost_reader', 'No cost reader in this agent’s account', 'The account of this agent’s Runtime has no cost reader role, so its billed cost is not collected.'],
    ['account_unreadable', 'This agent’s cost could not be read from its account', 'The last collection could not read the cost of the account this agent’s Runtime runs in.'],
    [
      'not_attributable',
      'This agent’s billed cost is not shown to you',
      'The account of this agent’s Runtime holds cells of more than one tenant, and a figure is of the whole account. The cost under the tags of this Runtime could be another tenant’s, so it is not shown to you.',
    ],
    ['untagged', 'The Runtime carries no tag to attribute cost by', 'Billed cost is attributed to an agent by the agent-id tag, and this agent’s Runtime does not carry one.'],
    [
      'tag_not_active',
      'The tag is not an active cost allocation tag',
      'AWS Cost Explorer attributes cost to an agent by the agent-id tag. That tag is not an active cost allocation tag in the payer account, so no figure exists for this agent. Once it is activated, it applies to cost from then on.',
    ],
    [
      'tag_status_unknown',
      'Not known whether the tag is an active cost allocation tag',
      'Either the agent-id tag is not activated as a cost allocation tag in the payer account, or nothing that carries it has been billed yet. The two cannot be told apart from this account.',
    ],
    [
      'no_spend',
      'No billed cost for this agent',
      'The agent-id tag is active, and AWS Cost Explorer returned no cost that carries this agent’s value of it for the current or the previous month.',
    ],
  ])('%s: says the state and why, and shows no amount', (state, heading, detail) => {
    // Amounts are sent on purpose: a state that has no figure never draws one.
    const sent = { state, detail: null, month_to_date_usd: 0, previous_month_usd: 12.5, daily: [{ date: '2026-11-29', usd: 1 }] };
    const view = agentCostView(sent);
    expect(view.state).toBe(state);
    expect(view.figures).toBe(false);
    expect(view.heading).toBe(heading);
    expect(view.detail).toBe(detail);
    expect([view.monthToDate, view.previousMonth]).toEqual([NOT_AVAILABLE, NOT_AVAILABLE]);
    expect(view.daily).toEqual([]);
    // Drawn, the card holds no amount at all, and it says the state.
    const card = textOf(drawnAgent(sent));
    expect(card).not.toContain('$');
    expect(card.startsWith(`${heading} ${detail}`)).toBe(true);
  });

  it('says what a figure would cover, and how far it can lag, only where one is stated or where the answer is that nothing was billed', () => {
    for (const state of ['ok', 'no_spend']) {
      expect(agentCostView({ ...COST, state }).basis).toBe(API_BASIS);
      // Cost of the last day may not have arrived yet, which matters most where the answer is "nothing".
      expect(agentCostView({ ...COST, state }).lag).toBe(API_LAG_NOTE);
    }
    for (const state of ['disabled', 'never_collected', 'snapshot_unreadable', 'no_runtime', 'runtime_not_read', 'no_cost_reader', 'account_unreadable', 'untagged', 'tag_not_active', 'tag_status_unknown', 'estimated']) {
      expect(agentCostView({ ...COST, state }).basis).toBeNull();
      expect(agentCostView({ ...COST, state }).lag).toBeNull();
    }
  });

  it('a state this build does not know: says that it is not known, and shows no amount', () => {
    const view = agentCostView({ state: 'estimated', month_to_date_usd: 5 });
    expect(view).toMatchObject({ state: null, figures: false, heading: AGENT_COST_UNKNOWN_HEADING, detail: AGENT_COST_UNKNOWN_DETAIL, monthToDate: NOT_AVAILABLE });
    expect(AGENT_COST_UNKNOWN_HEADING).toBe('The state of the billed cost is not known');
    expect(textOf(drawnAgent({ state: 'estimated', month_to_date_usd: 5 }))).not.toContain('$');
  });

  it('shows the API’s own sentence in place of its fallback, closed with a full stop and with any account id masked', () => {
    const view = agentCostView({ state: 'account_unreadable', detail: `The cost of the account of this agent’s Runtime could not be read. The cost reader role of account ${ACCOUNT} could not be assumed (AccessDenied)` });
    expect(view.heading).toBe('This agent’s cost could not be read from its account');
    expect(view.detail).toBe('The cost of the account of this agent’s Runtime could not be read. The cost reader role of account ••••3333 could not be assumed (AccessDenied).');
    // The same state is the answer when the account was read and the agent's own group was not kept: the heading fits both.
    const notKept = 'The account of this agent’s Runtime has more tag groups than the collector reads or keeps, and the one of this agent is not among them, so its cost is not known.';
    expect(agentCostView({ state: 'account_unreadable', detail: notKept })).toMatchObject({ heading: 'This agent’s cost could not be read from its account', detail: notKept, figures: false });
    expect(agentCostView({ state: 'estimated', detail: 'An estimate only.' }).detail).toBe('An estimate only.');
  });

  it('names the tags of a Runtime by their values as sent, also when a value has twelve digits (W5R-10)', () => {
    const code = `${'4'.repeat(8)}7788`;
    const inactive = 'agent-id is not an active cost allocation tag in the payer account, so no cost carries a value of it and none can be attributed to this agent.';
    const view = agentCostView({ state: 'tag_not_active', detail: inactive, tag: { key: 'agent-id', value: code }, tenant_tag: { key: 'tenant-id', value: 'travel' } });
    expect(view.tagLine).toBe(`Its Runtime carries agent-id=${code} and tenant-id=travel.`);
    // What a figure covers names the tag the same way when the API sends no sentence for it.
    expect(agentCostView({ state: 'ok', month_to_date_usd: 1, previous_month_usd: 2, tag: { key: 'agent-id', value: code } }).basis).toContain(`agent-id=${code}`);
    // A sentence of the API still has every number of twelve digits in it masked, the account id
    // among them: the page cannot tell them apart there. The tag is then said as sent beside it.
    const said = agentCostView({ state: 'tag_not_active', detail: `No cost carries agent-id=${code} in account ${ACCOUNT}.`, tag: { key: 'agent-id', value: code } });
    expect(said.detail).toBe('No cost carries agent-id=••••7788 in account ••••3333.');
    expect(said.tagLine).toBe(`Its Runtime carries agent-id=${code}.`);
    // Twin: a sentence that names the tags as they are drawn is not repeated by a line of its own.
    expect(agentCostView({ ...COST, state: 'no_spend', detail: `No billed cost of 2026-10 or 2026-11 carries ${PAIR} in this account.` }).tagLine).toBeNull();
  });

  it('shows no figure for a cost that could be another tenant’s, whatever was sent, and the API’s sentence for why', () => {
    // The API answers so in an account that tenants hold in different Regions, where the tags of a Runtime do not say whose the cost is.
    const said = 'The account of this agent’s Runtime holds cells of more than one tenant, and a figure is of the whole account, in every Region. The tenant-id tag of the Runtime names no tenant of that account that you hold, so the cost under its tags could be another tenant’s. It is not shown to you.';
    const view = agentCostView({ ...COST, state: 'not_attributable', detail: said });
    expect(view).toMatchObject({ state: 'not_attributable', figures: false, heading: 'This agent’s billed cost is not shown to you', detail: said, monthToDate: NOT_AVAILABLE, previousMonth: NOT_AVAILABLE });
    expect(view.daily).toEqual([]);
    expect(view.basis).toBeNull();
    // No amount of the agent is drawn. The budget of the cell, which is the caller's own, is left out here to see that.
    expect(textOf(drawnAgent({ ...COST, state: 'not_attributable', detail: said, budget: null }))).not.toContain('$');
    // Twin: the same answer with the state `ok` shows its figures.
    expect(agentCostView(COST)).toMatchObject({ figures: true, monthToDate: '$600.25' });
  });

  it('shows the API’s sentence whole where the Runtime’s own tags are why its cost is not shown: it names no tenant', () => {
    // The API answers so for a Runtime whose tags hold the tenant-id key in more than one spelling.
    const view = agentCostView({ ...COST, state: 'not_attributable', detail: API_SEVERAL_SPELLINGS });
    expect(view).toMatchObject({
      state: 'not_attributable',
      figures: false,
      heading: 'This agent’s billed cost is not shown to you',
      detail: API_SEVERAL_SPELLINGS,
      monthToDate: NOT_AVAILABLE,
      previousMonth: NOT_AVAILABLE,
    });
    // Drawn: the sentence as sent, under the same heading, and no amount.
    const card = textOf(drawnAgent({ ...COST, state: 'not_attributable', detail: API_SEVERAL_SPELLINGS, budget: null }));
    expect(card).toContain('This agent’s billed cost is not shown to you');
    expect(card).toContain(API_SEVERAL_SPELLINGS);
    expect(card).not.toContain('$');
    // The page has no sentence of its own about spellings: an API that names another cause is shown the same way.
    expect(`${cardSrc}${tabSrc}`).not.toMatch(/more than one spelling/);
    // Its line about the tags follows as after any sentence that does not name them, with the
    // value the API sends under the key itself. The API's sentence before it says that this is not all the tags hold.
    expect(view.tagLine).toBe(`Its Runtime carries ${PAIR}.`);
    // Twin: the sentence of an API that names no such cause is shown as it is, and an API that sends none gets the page's own.
    expect(agentCostView({ ...COST, state: 'not_attributable', detail: API_NOT_ATTRIBUTABLE }).detail).toBe(API_NOT_ATTRIBUTABLE);
    expect(agentCostView({ ...COST, state: 'not_attributable', detail: null }).detail).toBe(
      'The account of this agent’s Runtime holds cells of more than one tenant, and a figure is of the whole account. The cost under the tags of this Runtime could be another tenant’s, so it is not shown to you.',
    );
  });

  it.skipIf(apiViewSrc === '')('quotes the two sentences of a cost that is not shown as the API’s source writes them', () => {
    expect(apiSentence('SEVERAL_SPELLINGS_DETAIL')).toBe(API_SEVERAL_SPELLINGS);
    expect(apiSentence('NOT_ATTRIBUTABLE_DETAIL')).toBe(API_NOT_ATTRIBUTABLE);
    // Both are sent under the one state, so the page tells them apart by nothing but the sentence.
    expect(apiViewSrc).toMatch(/said\(\s*NOT_ATTRIBUTABLE,\s*SEVERAL_SPELLINGS_DETAIL if facts\.several_spellings else NOT_ATTRIBUTABLE_DETAIL,?\s*\)/);
    // Twin: a name the source does not assign finds nothing.
    expect(apiSentence('NO_SUCH_DETAIL')).toBeNull();
  });

  it('names another tag key when the API attributes by one', () => {
    const view = agentCostView({ state: 'untagged', tag: { key: 'workload-id', value: null } });
    expect(view.detail).toBe('Billed cost is attributed to an agent by the workload-id tag, and this agent’s Runtime does not carry one.');
    expect(view.tagLine).toBeNull();
  });

  it('says which tags the Runtime carries beside a state whose sentence does not name them', () => {
    const inactive = 'agent-id is not an active cost allocation tag in the payer account, so no cost carries a value of it and none can be attributed to this agent.';
    expect(agentCostView({ ...COST, state: 'tag_not_active', detail: inactive }).tagLine).toBe(`Its Runtime carries ${PAIR}.`);
    // Without a tenant tag only the one tag is named; without a value nothing is.
    expect(agentCostView({ state: 'tag_not_active', detail: inactive, tag: { key: 'agent-id', value: 'travel-agent' }, tenant_tag: { key: 'tenant-id', value: null } }).tagLine).toBe(
      'Its Runtime carries agent-id=travel-agent.',
    );
    expect(agentCostView({ state: 'tag_not_active', detail: inactive, tag: { key: 'agent-id', value: null } }).tagLine).toBeNull();
    // Not where the API's sentence already names them.
    expect(agentCostView({ ...COST, state: 'no_spend', detail: `No billed cost of 2026-10 or 2026-11 carries ${PAIR} in this account.` }).tagLine).toBeNull();
  });

  it('shows the budget of the cell beside a state that has no figure, with the API’s note', () => {
    const note = 'The budget filters on a tag that is not an active cost allocation tag, so AWS Budgets counts no spend against it.';
    const view = agentCostView({ state: 'tag_not_active', budget: { ...BUDGET, actual_usd: 0, used_pct: 0, forecast_usd: null, note } });
    expect(view.budget).toEqual([
      'Budget of this agent’s cell (agenticai-nonprod-retail): $0.00 of $500.00 spent (0%).',
      'It counts cost that carries the application-id tag.',
      note,
    ]);
  });
});

describe('the cost page, drawn', () => {
  it('ok: draws the figures, the tags, the accounts, the split by agent with a link to its agent, the budgets and the tags on the Runtimes', () => {
    const markup = drawnSummary(OK);
    const page = textOf(markup);
    for (const heading of ['Cost allocation tags', 'Accounts', 'Cost by tag', 'Budgets', 'Tags on the Runtimes']) expect(page).toContain(heading);
    expect(page).toContain('Month to date (2026-11) $1,200.50');
    expect(page).toContain('Allocated to an agent $800.25');
    expect(page).toContain('Unblended cost in USD. Not counted: credit, refund and tax.');
    expect(page).toContain(API_LAG_NOTE);
    expect(page).toContain(COST_SOURCE_NOTE);
    expect(page).toContain('No cost is collected from workstream-two');
    // The API's note about the account that gave no figure.
    expect(page).toContain('1 account(s) with a cost reader gave no figures, so their cost is in no total.');
    expect(page).toContain(TAG_STATUS_ONLY_NOTE);
    expect(markup).toContain('<a class="text-blue-700 hover:underline" href="/agents/recAlpha0001?tab=cost" data-discover="true">travel-agent</a>');
    // The row the inventory does not know is text, not a link.
    expect(markup).not.toMatch(/<a[^>]*>retail-agent<\/a>/);
    expect(page).not.toContain(COST_DISABLED_TITLE);
    // The first split is the one by agent, and the four are offered as tabs.
    expect(markup.match(/role="tab"/g)).toHaveLength(4);
    expect(markup).toMatch(/aria-selected="true"[^>]*>By agent</);
    // No account id is drawn in full, and none in the API's own masking.
    expect(markup).not.toContain('*');
    expect(page).toContain('workstream-one (••••3333)');
  });

  it('tags not active: draws "Not available" with the reason where a figure would be, and no amount of zero', () => {
    const page = textOf(drawnSummary(INACTIVE));
    expect(page).toContain('Allocated to an agent Not available The agent-id tag is not an active cost allocation tag, so no cost is attributed by it.');
    expect(page).toContain('Not available. The agent-id tag is not an active cost allocation tag, so no cost is attributed by it.');
    expect(page).toContain(API_ACTIVATE);
    expect(page).toContain(API_BUDGET_NOT_FOUND);
    expect(page).not.toContain('$0.00');
    // What was read is still shown: the total of the accounts.
    expect(page).toContain('Month to date (2026-11) $1,200.50');
  });

  it('disabled: draws the explanation in place of every figure, and still the tags on the Runtimes', () => {
    const disabled: CostSummary = { state: 'disabled', detail: 'Billed cost is not switched on in this deployment.', resource_tag_coverage: OK.resource_tag_coverage, totals: { month_to_date_usd: 0 }, allocation: OK.allocation };
    const page = textOf(drawnSummary(disabled));
    expect(page.startsWith(`${COST_DISABLED_TITLE} Billed cost is not switched on in this deployment. ${COST_DISABLED_BODY}`)).toBe(true);
    expect(page).toContain('Tags on the Runtimes 3 Runtimes were read.');
    for (const absent of ['Month to date', 'Cost allocation tags', 'Accounts', 'Budgets', 'Cost by tag', '$']) expect(page).not.toContain(absent);
    // Without the Runtime counts only the explanation is drawn.
    expect(textOf(drawnSummary({ state: 'disabled' }))).toBe(`${COST_DISABLED_TITLE} ${COST_DISABLED_BODY} ${COST_SOURCE_NOTE}`);
  });

  it('never_collected: draws the explanation in place of every figure, and names the accounts without a cost reader', () => {
    const page = textOf(drawnSummary({ state: 'never_collected', interval_hours: 12, accounts_without_cost_reader: ['workstream-two'] }));
    expect(page.startsWith(`${COST_NEVER_TITLE} The collector has not completed a run yet. It runs every 12 hours`)).toBe(true);
    expect(page).toContain('No cost is collected from workstream-two: the account has no cost reader role.');
    for (const absent of ['Month to date', 'Accounts', '$']) expect(page).not.toContain(absent);
  });

  it('snapshot_unreadable: draws the explanation once, although the API sends its sentence as a note too', () => {
    const sent = 'The stored cost snapshot could not be read (AccessDeniedException).';
    const markup = drawnSummary({ state: 'snapshot_unreadable', detail: sent, warnings: [sent] });
    expect(textOf(markup)).toBe(`${COST_UNREADABLE_TITLE} ${sent} ${COST_UNREADABLE_RETRY} Retry`);
    // Asking again can read the snapshot, so Retry is offered here, and in no other state without figures.
    expect(markup.match(/<button type="button"[^>]*>Retry<\/button>/g)).toHaveLength(1);
    for (const state of ['disabled', 'never_collected']) expect(drawnSummary({ state })).not.toContain('<button');
    expect(pageSrc).toContain('<CostSummaryView summary={data} onRetry={reload} />');
  });

  it('stale: draws the figures under a warning, said once', () => {
    const sent = 'The last collection finished more than 24 hours ago, which is twice the collector’s interval, so the figures can be out of date.';
    const markup = drawnSummary({ ...OK, state: 'stale', detail: sent, warnings: [sent] });
    expect(markup).toMatch(/role="status"[^>]*>The last collection finished more than 24 hours ago/);
    expect(textOf(markup).split(sent)).toHaveLength(2);
    expect(textOf(markup)).toContain('Month to date (2026-11) $1,200.50');
    // The twin: a current snapshot carries no such warning.
    expect(drawnSummary(OK)).not.toContain('The last collection finished');
  });

  it('an answer that holds nothing: draws no amount at all, and says what is not known', () => {
    const page = textOf(drawnSummary({ state: 'ok' }));
    expect(page).not.toContain('$');
    expect(page).toContain('Month to date Not available');
    expect(page).toContain('The API listed no tag, so the status of the tags is not known.');
    expect(page).toContain('No account was read at the last collection.');
    expect(page).toContain('The API listed no budget.');
    expect(page).not.toContain('Tags on the Runtimes');
  });
});

describe('the cost page and the card of an agent', () => {
  it('make one read each, and no write', () => {
    expect([...pageSrc.matchAll(/(\w+Api)\.(\w+)\(/g)].map((m) => `${m[1]}.${m[2]}`)).toEqual(['costApi.summary']);
    expect([...cardSrc.matchAll(/(\w+Api)\.(\w+)\(/g)].map((m) => `${m[1]}.${m[2]}`)).toEqual(['costApi.agent']);
    for (const source of [pageSrc, cardSrc]) expect(source).not.toMatch(/\.(post|put|patch|delete)\s*[<(]|<form|<input|<select|<textarea/);
  });

  it('the page: tells an API that does not serve cost, a refusal of the caller, and a failure apart, in that order', () => {
    const notServed = pageSrc.indexOf(') : isRouteNotServed(cause) ? (');
    const refused = pageSrc.indexOf(') : refusal ? (');
    const failed = pageSrc.indexOf(') : error || !data ? (');
    expect(notServed).toBeGreaterThan(-1);
    expect(refused).toBeGreaterThan(notServed);
    expect(failed).toBeGreaterThan(refused);
    expect(pageSrc).toContain('title="The cost overview is not available here"');
    expect(pageSrc).toContain('const refusal = roleRefusal(cause);');
    // A failure offers Retry; a refusal of the caller does not, because asking again changes nothing.
    expect(pageSrc).toContain('<ErrorCard title="Couldn’t load the cost overview" message={error ?? \'No data was returned.\'} onRetry={reload} />');
    expect(pageSrc).toContain('<NoticeCard notice={refusal} />');
  });

  it('the card: is absent against an API that does not serve it, and shows any other failure as one', () => {
    expect(cardSrc).toContain('if (isRouteNotServed(cause)) return null;');
    expect(cardSrc.indexOf('if (isRouteNotServed(cause)) return null;')).toBeLessThan(cardSrc.indexOf('<ErrorCard title="Couldn’t load the billed cost"'));
    // Only a 404 for the route hides it: one that names the agent is a failure.
    expect(cardSrc).not.toMatch(/\bisNotFound\b/);
  });

  it('the Cost tab: puts what was billed above what was used, and labels the two', () => {
    expect(BILLED_LABEL).toBe('Billed (AWS Cost Explorer)');
    expect(USAGE_LABEL).toBe('Usage (telemetry)');
    const billed = tabSrc.indexOf('<BilledCostCard agentId={agentId} />');
    const usage = tabSrc.indexOf('{USAGE_LABEL}');
    expect(billed).toBeGreaterThan(-1);
    expect(usage).toBeGreaterThan(billed);
    expect(cardSrc).toContain('{BILLED_LABEL}');
    expect(tabSrc.match(/<BilledCostCard\b/g)).toHaveLength(1);
  });

  it('the Cost tab: asks for the billed cost of every agent, and for its usage only where a reader role can read it', () => {
    expect(tabSrc).toContain("{noReader ? <NoReaderCard body={noReaderSentence('its usage')} /> : <Usage agentId={agentId} />}");
    expect(agentPageSrc).toContain('<CostTab agentId={agent.id} noReader={noReader} />');
    // The telemetry is read inside the part that a missing reader role replaces.
    expect(tabSrc.indexOf('observabilityApi.getAgentMetrics(')).toBeGreaterThan(tabSrc.indexOf('function Usage('));
  });

  it('the Cost tab: leaves the telemetry as it was, the notice that it cannot price usage included', () => {
    expect(tabSrc).toContain('const costAvailable = metrics?.cost_available !== false;');
    expect(tabSrc).toContain('...(costAvailable ? [] : [COST_UNAVAILABLE_NOTE])');
    expect(tabSrc).toContain('<Kpi label="Total Tokens"');
    expect(tabSrc).toContain('<Kpi label="Total Traces"');
  });

  it('the card of an agent, drawn: two amounts for ok with the API’s sentences, and the daily cost behind a disclosure', () => {
    const markup = drawnAgent({
      state: 'ok',
      detail: 'Billed cost that carries agent-id=travel-agent and no tenant-id in this account, as the collector last read it.',
      tag: { key: 'agent-id', value: 'travel-agent' },
      month: '2026-11',
      previous_month: '2026-10',
      month_to_date_usd: 600.25,
      previous_month_usd: null,
      daily: [{ date: '2026-11-29', usd: 20.5 }],
      lag_note: API_LAG_NOTE,
    });
    const card = textOf(markup);
    expect(card).toContain('Month to date (2026-11) $600.25');
    expect(card).toContain('Previous month (2026-10) Not available');
    expect(card).toContain('Billed cost that carries agent-id=travel-agent and no tenant-id in this account, as the collector last read it.');
    expect(card).not.toContain('Its Runtime carries');
    expect(card).toContain(API_LAG_NOTE);
    expect(markup).toContain('<details');
    expect(card).toContain('Daily cost of the last day');
    expect(card).toContain('2026-11-29 $20.50');
    expect(card).not.toContain('$0.00');
  });
});
