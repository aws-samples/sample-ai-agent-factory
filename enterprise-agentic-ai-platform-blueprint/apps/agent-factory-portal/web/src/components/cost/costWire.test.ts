// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it } from 'vitest';
import {
  AGENT_COST_ACCOUNT_UNREADABLE,
  AGENT_COST_ACTIVE_SINCE,
  AGENT_COST_DISABLED,
  AGENT_COST_FIXTURES,
  AGENT_COST_NEVER_COLLECTED,
  AGENT_COST_NO_RUNTIME,
  AGENT_COST_OK,
  AGENT_COST_RUNTIME_NOT_READ,
  AGENT_COST_SNAPSHOT_UNREADABLE,
  AGENT_COST_STALE,
  AGENT_COST_TAG_NOT_ACTIVE,
  AGENT_COST_TAG_STATUS_UNKNOWN,
  COST_SUMMARY_ACCOUNT_NOT_READ,
  COST_SUMMARY_DISABLED,
  COST_SUMMARY_FIXTURES,
  COST_SUMMARY_NEVER_COLLECTED,
  COST_SUMMARY_OK,
  COST_SUMMARY_SNAPSHOT_UNREADABLE,
  COST_SUMMARY_STALE,
  COST_SUMMARY_TAGS_NOT_ACTIVE,
  COST_SUMMARY_TAG_STATUS_UNKNOWN,
} from '../../api/costWireFixtures';
import { BilledCostBody } from './BilledCostCard';
import { CostSummaryView } from './CostOverview';
import {
  AGENT_COST_STALE_NOTE,
  COST_DISABLED_TITLE,
  COST_NEVER_TITLE,
  COST_UNREADABLE_TITLE,
  DIMENSIONS,
  KNOWN_WORDS,
  NOT_AVAILABLE,
  NOT_KNOWN,
  TAG_STATUS_ONLY_NOTE,
  accountRows,
  agentCostState,
  agentCostView,
  budgetRows,
  costState,
  costTiles,
  dimensionView,
  summaryNotes,
  summaryNotice,
  summaryWarning,
  tagRows,
} from './costView';

/**
 * The views of billed cost, run on what the API itself answers: `costWireFixtures.ts` is a copy
 * of the API's own answer files for the two reads, in the states a screen has to draw. The
 * tests beside this one (`costView.test.ts`) cover every rule with answers written for it;
 * these hold the rules to the API's real answers, sentence for sentence.
 */

// The API's own files, when they are in the tree beside the front end. Read as they are.
const apiFiles = import.meta.glob('../../../../api/tests/fixtures/wire-cost/*.json', { eager: true, import: 'default' }) as Record<string, unknown>;
const apiAnswers = Object.fromEntries(Object.entries(apiFiles).map(([path, answer]) => [path.slice(path.lastIndexOf('/') + 1), answer]));

const sources = import.meta.glob('../../**/*.{ts,tsx}', { query: '?raw', import: 'default', eager: true }) as Record<string, string>;
const production = Object.entries(sources).filter(([path]) => !path.endsWith('.test.ts'));

const sorted = (names: readonly string[]) => [...names].sort();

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

const drawnSummary = (summary: (typeof COST_SUMMARY_FIXTURES)[string]) =>
  renderToStaticMarkup(createElement(MemoryRouter, null, createElement(CostSummaryView, { summary, onRetry: () => undefined })));
const drawnAgent = (cost: (typeof AGENT_COST_FIXTURES)[string]) => renderToStaticMarkup(createElement(BilledCostBody, { view: agentCostView(cost) }));

const summaries = Object.entries(COST_SUMMARY_FIXTURES);
const agents = Object.entries(AGENT_COST_FIXTURES);

describe('the copy of the API’s own answers for billed cost', () => {
  it('holds answers of both reads, in the states a screen has to draw', () => {
    expect(summaries.length).toBeGreaterThanOrEqual(8);
    expect(agents.length).toBeGreaterThanOrEqual(11);
    for (const [name] of summaries) expect(name).toMatch(/^cost-summary\.[a-z-]+\.json$/);
    for (const [name] of agents) expect(name).toMatch(/^agent-cost\.[a-z-]+\.json$/);
    // Every state of the overview, and the states of an agent the API's fleet reaches.
    expect(sorted([...new Set(summaries.map(([, answer]) => answer.state))])).toEqual(sorted(KNOWN_WORDS.summaryStates));
    expect([...new Set(agents.map(([, answer]) => answer.state))].length).toBeGreaterThanOrEqual(9);
  });

  // Without the API's files beside it (the front end checked out alone) there is nothing to compare with.
  it.skipIf(Object.keys(apiAnswers).length === 0)('is word for word what the API’s files hold now', () => {
    // After the API changed an answer: `node scripts/sync-wire-fixtures.mjs`, then the type check and the tests.
    const copied = { ...COST_SUMMARY_FIXTURES, ...AGENT_COST_FIXTURES } as Record<string, unknown>;
    expect(sorted(Object.keys(apiAnswers))).toEqual(sorted(Object.keys(copied)));
    for (const [name, answer] of Object.entries(apiAnswers)) {
      expect(copied[name], name).toEqual(answer);
    }
  });

  it('is test data: nothing the portal ships imports it', () => {
    expect(sources['../../api/costWireFixtures.ts']).toContain('Test data: nothing the portal ships imports this');
    expect(production.filter(([, text]) => /from '[^']*[wW]ireFixtures'/.test(text)).map(([path]) => path)).toEqual([]);
  });

  it('holds no account id in full', () => {
    const text = sources['../../api/costWireFixtures.ts'];
    expect(text).not.toMatch(/\d{12}/);
    expect(text).toContain('"account": "********2222"');
  });
});

describe('every answer of the API for the cost overview', () => {
  it.each(summaries)('%s: every word of it is one this build words', (_name, answer) => {
    expect(costState(answer.state)).not.toBeNull();
    for (const row of accountRows(answer)) expect(row.badge.label).not.toBe(NOT_KNOWN);
    for (const account of answer.accounts ?? []) expect(KNOWN_WORDS.accountStates).toContain(account.state);
    for (const tag of answer.tags ?? []) {
      expect(KNOWN_WORDS.tagStatuses).toContain(tag.status);
      expect(KNOWN_WORDS.tagSources).toContain(tag.source);
    }
    for (const budget of answer.budgets ?? []) expect(KNOWN_WORDS.budgetStates).toContain(budget.state);
    expect(Object.keys(answer.allocation ?? {})).toEqual(DIMENSIONS.map((dimension) => dimension.id));
  });

  it.each(summaries)('%s: is drawn without an account id in the API’s masking, and without an amount where it has no figure', (_name, answer) => {
    const markup = drawnSummary(answer);
    const page = textOf(markup);
    expect(markup).not.toContain('*');
    expect(page).not.toMatch(/\d{12}/);
    const without = summaryNotice(answer) !== null;
    expect(without).toBe(['disabled', 'never_collected', 'snapshot_unreadable'].includes(answer.state));
    if (without) {
      expect(page).not.toContain('$');
      expect(page).not.toContain('Month to date');
    } else {
      expect(page).toContain('Month to date (2026-11) $');
    }
    // A figure by a tag is drawn only where the API says the split has one.
    for (const dimension of DIMENSIONS) {
      const view = dimensionView(answer, dimension.id);
      expect(view.available).toBe(answer.allocation?.[dimension.id]?.available === true);
      if (!view.available) expect(view.rows).toEqual([]);
    }
    // Each note of the API is on the page once, and so is the sentence of its state.
    for (const note of summaryNotes(answer)) expect(page.split(note)).toHaveLength(2);
    if (answer.detail) expect(page.split(answer.detail)).toHaveLength(2);
  });

  it('ok: the four figures, every account read, the splits with their rows and the budgets', () => {
    expect(costTiles(COST_SUMMARY_OK).map((tile) => [tile.key, tile.figure])).toEqual([
      ['total', '$78.50'],
      ['allocated', '$18.50'],
      ['unallocated', '$60.00'],
      ['coverage', '23.6%'],
    ]);
    expect(costTiles(COST_SUMMARY_OK)[0].lines).toEqual(['The sum of the 2 accounts that were read.', 'Previous month (2026-10): $50.75.']);
    expect(accountRows(COST_SUMMARY_OK).map((row) => [row.account, row.badge.label, row.monthToDate])).toEqual([
      ['place-one (••••2222)', 'Read', '$35.75'],
      ['place-two (••••3333)', 'Read', '$42.75'],
    ]);
    const byAgent = dimensionView(COST_SUMMARY_OK, 'agent');
    expect(byAgent.rows.map((row) => [row.value, row.tenant, row.agentRef])).toEqual([
      ['beta-agent', 'ws2', 'recBeta00001'],
      ['alpha-agent', 'ws1', 'recAlpha0001'],
      ['delta-agent', 'ws2', 'recCross0001'],
      ['gamma-agent', 'ws2', 'gamma_agent-GGGGGGGGGG'],
      // Cost that carries a tag no agent of the inventory carries is listed, and links to nothing.
      ['hub9-tools', 'hub9', null],
      ['ws1-tools', 'ws1', null],
      ['ws2-tools', 'ws2', null],
    ]);
    // A previous month in which nothing was billed is a zero that was read.
    expect(byAgent.rows[2]).toMatchObject({ monthToDate: '$2.25', previousMonth: '$0.00' });
    expect(dimensionView(COST_SUMMARY_OK, 'cost_centre').rows.map((row) => row.value)).toEqual(['cc-ws2', 'cc-ws1', 'none']);
    expect(budgetRows(COST_SUMMARY_OK).map((row) => [row.name, row.tenant, row.limit, row.actual, row.forecast, row.used])).toEqual([
      // A forecast AWS Budgets did not give is said, not drawn as zero.
      ['agenticai-nonprod-hub9', 'hub9 (nonprod)', '$999.00', '$77.70', NOT_AVAILABLE, '7.8%'],
      ['agenticai-nonprod-ws1', 'ws1 (nonprod)', '$100.00', '$40.50', '$81.00', '40.5%'],
      ['agenticai-prod-ws2', 'ws2 (prod)', '$250.00', '$12.00', '$24.00', '4.8%'],
    ]);
    expect(summaryWarning(COST_SUMMARY_OK)).toBeNull();
    // The tag that is reported with its status only says so; a tag that has been active for years says since when, and no more.
    const rows = tagRows(COST_SUMMARY_OK.tags);
    expect(rows.map((row) => [row.key, row.badge.label, row.toDo])).toEqual([
      ['agent-id', 'Active', null],
      ['tenant-id', 'Active', null],
      ['application-id', 'Active', null],
      ['cost-centre', 'Active', null],
      ['environment', 'Active', null],
    ]);
    expect(rows[0].notes).toEqual(['Active since 2020-01-01.']);
    expect(rows[4].notes).toEqual(['Active since 2020-01-01.', TAG_STATUS_ONLY_NOTE]);
  });

  it('tags not active: no figure by any tag, each tag with the API’s sentence of what to do, and the total of the accounts still there', () => {
    const tiles = costTiles(COST_SUMMARY_TAGS_NOT_ACTIVE);
    expect(tiles.map((tile) => [tile.key, tile.figure, tile.available])).toEqual([
      ['total', '$78.50', true],
      ['allocated', NOT_AVAILABLE, false],
      ['unallocated', NOT_AVAILABLE, false],
      ['coverage', NOT_AVAILABLE, false],
    ]);
    expect(tiles[1].lines).toEqual(['The agent-id tag is not an active cost allocation tag, so no cost is attributed by it.']);
    for (const row of tagRows(COST_SUMMARY_TAGS_NOT_ACTIVE.tags)) {
      expect(row.badge.label).toBe('Not active');
      expect(row.source).toBe('Read from the payer account');
      expect(row.toDo).toBe(
        'Activate this tag as a cost allocation tag in the payer account. It can take up to 24 hours to take effect, and it applies to cost from then on unless a backfill is requested.',
      );
    }
    for (const dimension of DIMENSIONS) expect(dimensionView(COST_SUMMARY_TAGS_NOT_ACTIVE, dimension.id).reason).toContain('is not an active cost allocation tag');
    // The budgets were read; the API's note says what their figures do not count.
    for (const row of budgetRows(COST_SUMMARY_TAGS_NOT_ACTIVE)) {
      expect(row.notes).toEqual([
        'It counts cost that carries the application-id tag.',
        'The budget filters on a tag that is not an active cost allocation tag, so AWS Budgets counts no spend against it.',
      ]);
    }
    expect(textOf(drawnSummary(COST_SUMMARY_TAGS_NOT_ACTIVE))).not.toContain('$0.00');
  });

  it('tag status unknown: says that it is not known, never that the tags are inactive, with the API’s sentences', () => {
    const tiles = costTiles(COST_SUMMARY_TAG_STATUS_UNKNOWN);
    expect(tiles[1]).toMatchObject({ figure: NOT_AVAILABLE, lines: ['Whether the agent-id tag is an active cost allocation tag is not known, so no cost is attributed by it.'] });
    const rows = tagRows(COST_SUMMARY_TAG_STATUS_UNKNOWN.tags);
    for (const row of rows) {
      expect(row.badge.label).toBe(NOT_KNOWN);
      expect(row.source).toBe('Not determined: the payer account was not read, and no cost with a value of this tag came back');
    }
    expect(rows[0].toDo).toContain('Either it is not activated in the payer account, or nothing that carries it has been billed yet.');
    // The API's sentence for the tag that is reported with its status only already says so: it is said once.
    expect(rows[4].toDo).toBe('No figure is grouped by this tag, so its status is known only from the payer account. Deploy the billing tag reader there to read it.');
    expect(rows[4].notes).toEqual([]);
    const page = textOf(drawnSummary(COST_SUMMARY_TAG_STATUS_UNKNOWN));
    expect(page).toContain('The status of the cost allocation tags could not be read from the payer account (AccessDeniedException), so it is taken from the cost that came back.');
    expect(page).not.toContain('Not active');
  });

  it('an account that could not be read: its state with the API’s reason and no amount, and the total of the others', () => {
    const rows = accountRows(COST_SUMMARY_ACCOUNT_NOT_READ);
    expect(rows.map((row) => [row.account, row.badge.label, row.monthToDate, row.previousMonth])).toEqual([
      ['place-one (••••2222)', 'Cost reader not usable', NOT_AVAILABLE, NOT_AVAILABLE],
      ['place-two (••••3333)', 'Read', '$42.75', '$26.25'],
    ]);
    expect(rows[0].detail).toBe(
      "The cost reader role of this account could not be assumed (AccessDenied). Either the account has not deployed the role, or the role does not trust this portal's collector with the external id it presents.",
    );
    expect(costTiles(COST_SUMMARY_ACCOUNT_NOT_READ)[0]).toMatchObject({
      figure: '$42.75',
      lines: ['The one account that was read. 1 account gave no figure and is not in it.', 'Previous month (2026-10): $26.25.'],
    });
    // The API's notes: since when the tags are active, and that an account is in no total.
    expect(summaryNotes(COST_SUMMARY_ACCOUNT_NOT_READ)).toHaveLength(2);
    expect(summaryNotes(COST_SUMMARY_ACCOUNT_NOT_READ)[1]).toBe('1 account(s) with a cost reader gave no figures, so their cost is in no total.');
    expect(tagRows(COST_SUMMARY_ACCOUNT_NOT_READ.tags)[0].notes).toEqual(['Active since 2026-11-29.']);
    // A budget that does not exist says so in the API's sentence, and shows no amount.
    expect(budgetRows(COST_SUMMARY_ACCOUNT_NOT_READ)).toMatchObject([
      {
        name: 'agenticai-prod-ws2',
        badge: { label: 'No such budget' },
        limit: NOT_AVAILABLE,
        notes: ["The account has no budget named agenticai-prod-ws2. The cell's Workload stack creates one when it is given a notification address."],
      },
    ]);
  });

  it('stale: the figures under the API’s warning, said once', () => {
    expect(summaryWarning(COST_SUMMARY_STALE)).toBe(
      "The last collection finished more than 24 hours ago, which is twice the collector's interval, so the figures can be out of date.",
    );
    // The API sends the same sentence among its notes; the page does not repeat it.
    expect(COST_SUMMARY_STALE.warnings).toEqual([COST_SUMMARY_STALE.detail]);
    expect(summaryNotes(COST_SUMMARY_STALE)).toEqual([]);
    expect(costTiles(COST_SUMMARY_STALE)[0].figure).toBe('$78.50');
  });

  it('disabled, never collected and unreadable: the explanation with the API’s sentence in place of every figure, and the tags on the Runtimes', () => {
    const cases = [
      [COST_SUMMARY_DISABLED, COST_DISABLED_TITLE, 'Billed cost is not switched on in this deployment.'],
      [COST_SUMMARY_NEVER_COLLECTED, COST_NEVER_TITLE, 'The cost collector has not stored a snapshot yet. It runs on a schedule, and the first figures appear after its first run.'],
      [COST_SUMMARY_SNAPSHOT_UNREADABLE, COST_UNREADABLE_TITLE, 'The stored cost snapshot could not be read (InternalServerError).'],
    ] as const;
    for (const [answer, title, sentence] of cases) {
      const notice = summaryNotice(answer)!;
      expect(notice.title).toBe(title);
      expect(notice.lines[0]).toBe(sentence);
      const page = textOf(drawnSummary(answer));
      expect(page.startsWith(`${title} ${sentence}`)).toBe(true);
      expect(page).toContain('Tags on the Runtimes 5 Runtimes were read. 1 Runtime could not be read and is not counted.');
      for (const absent of ['Cost allocation tags', 'Accounts', 'Budgets', 'Cost by tag']) expect(page).not.toContain(absent);
    }
    // Only the snapshot that could not be read offers Retry: asking again can read it.
    expect(drawnSummary(COST_SUMMARY_SNAPSHOT_UNREADABLE)).toContain('>Retry</button>');
    expect(drawnSummary(COST_SUMMARY_DISABLED)).not.toContain('<button');
    expect(drawnSummary(COST_SUMMARY_NEVER_COLLECTED)).not.toContain('<button');
  });
});

describe('every answer of the API for the billed cost of one agent', () => {
  it.each(agents)('%s: its state is one this build words, and it shows amounts only when the state is ok', (_name, answer) => {
    const view = agentCostView(answer);
    expect(agentCostState(answer.state)).not.toBeNull();
    expect(view.figures).toBe(answer.state === 'ok');
    const card = textOf(drawnAgent(answer));
    expect(card).not.toMatch(/\d{12}|\*/);
    if (view.figures) {
      expect(card).toContain('Month to date (2026-11) $');
      expect(card).toContain(String(answer.detail));
    } else {
      expect([view.monthToDate, view.previousMonth]).toEqual([NOT_AVAILABLE, NOT_AVAILABLE]);
      expect(card).not.toContain('Month to date');
      // The state in words, then the API's own sentence.
      expect(card.startsWith(`${view.heading} ${answer.detail}`)).toBe(true);
      expect(view.daily).toEqual([]);
    }
  });

  it('ok: both months, the API’s sentence about the figure, what it covers, and thirty days', () => {
    const view = agentCostView(AGENT_COST_OK);
    expect(view).toMatchObject({
      monthLabel: 'Month to date (2026-11)',
      previousLabel: 'Previous month (2026-10)',
      monthToDate: '$3.75',
      previousMonth: '$3.00',
      detail: 'Billed cost that carries agent-id=alpha-agent and tenant-id=ws1 in this account, as the collector last read it.',
      stale: null,
      // The API's sentences name the two tags, so they are not said again.
      tagLine: null,
      lag: 'AWS Cost Explorer data can be up to 24 hours behind, and the figures of the current month are an estimate.',
    });
    expect(view.basis).toContain('What the agent uses in another account, such as an inference profile or a Tool Gateway in the Platform account, is not in this figure.');
    expect(view.daily).toHaveLength(30);
    expect(view.budget[0]).toBe('Budget of this agent’s cell (agenticai-nonprod-ws1): $40.50 of $100.00 spent (40.5%). Forecast for the month: $81.00.');
  });

  it('ok after a tag became active within the two months: the API’s sentence says since when, and a budget that does not exist says so', () => {
    const view = agentCostView(AGENT_COST_ACTIVE_SINCE);
    expect(view.figures).toBe(true);
    expect(view.detail).toContain('became active on 2026-11-29');
    expect(view.budget).toEqual(["The account has no budget named agenticai-prod-ws2. The cell's Workload stack creates one when it is given a notification address."]);
  });

  it('stale: keeps the figure and says that it is from a collection that is overdue', () => {
    const view = agentCostView(AGENT_COST_STALE);
    expect(view).toMatchObject({ figures: true, monthToDate: '$3.75', stale: AGENT_COST_STALE_NOTE });
    expect(textOf(drawnAgent(AGENT_COST_STALE))).toContain(AGENT_COST_STALE_NOTE);
    // The twin: the current answer carries no such note.
    expect(textOf(drawnAgent(AGENT_COST_OK))).not.toContain(AGENT_COST_STALE_NOTE);
  });

  it('words each state without figures with its own heading, over the API’s sentence', () => {
    const headings = [
      [AGENT_COST_DISABLED, 'Billed cost is not collected in this deployment'],
      [AGENT_COST_NEVER_COLLECTED, 'No cost has been collected yet'],
      [AGENT_COST_SNAPSHOT_UNREADABLE, 'The stored cost could not be read'],
      [AGENT_COST_NO_RUNTIME, 'No Runtime whose cost could be shown'],
      [AGENT_COST_RUNTIME_NOT_READ, 'The tags of the Runtime are not known'],
      [AGENT_COST_ACCOUNT_UNREADABLE, 'This agent’s cost could not be read from its account'],
      [AGENT_COST_TAG_NOT_ACTIVE, 'The tag is not an active cost allocation tag'],
      [AGENT_COST_TAG_STATUS_UNKNOWN, 'Not known whether the tag is an active cost allocation tag'],
    ] as const;
    for (const [answer, heading] of headings) {
      const view = agentCostView(answer);
      expect(view.heading).toBe(heading);
      expect(view.detail).toBe(answer.detail);
      // What a figure would cover, and how far it can lag, is not said beside a state that has none.
      expect(view.basis).toBeNull();
      expect(view.lag).toBeNull();
    }
  });

  it('tag not active: says which tags the Runtime carries, and shows the budget of the cell with the API’s note', () => {
    const view = agentCostView(AGENT_COST_TAG_NOT_ACTIVE);
    expect(view.tagLine).toBe('Its Runtime carries agent-id=alpha-agent and tenant-id=ws1.');
    expect(view.budget).toEqual([
      'Budget of this agent’s cell (agenticai-nonprod-ws1): $40.50 of $100.00 spent (40.5%). Forecast for the month: $81.00.',
      'It counts cost that carries the application-id tag.',
      'The budget filters on a tag that is not an active cost allocation tag, so AWS Budgets counts no spend against it.',
    ]);
    // The same line stands beside a status that is not known.
    expect(agentCostView(AGENT_COST_TAG_STATUS_UNKNOWN).tagLine).toBe('Its Runtime carries agent-id=alpha-agent and tenant-id=ws1.');
  });

  it('an agent without a Runtime, or whose Runtime was not read: names no tag, because none is known', () => {
    for (const answer of [AGENT_COST_NO_RUNTIME, AGENT_COST_RUNTIME_NOT_READ]) {
      expect(agentCostView(answer).tagLine).toBeNull();
      expect(agentCostView(answer).budget).toEqual([]);
    }
  });
});
