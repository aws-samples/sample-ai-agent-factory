// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import type { AgentCost, CostAccount, CostAllocation, CostBudget, CostSummary, CostTag, ResourceTagCoverage } from '../../api/client';
import { maskAccountIds } from '../shared/arnDisplay';
import { asSentence } from '../shared/sentence';

/**
 * Wording for billed cost: the fleet's cost page and the "Billed cost" card of an agent.
 *
 * The figures come from AWS Cost Explorer through a snapshot that a scheduled collector
 * writes, so most of what this module does is say honestly why a figure is not there: the
 * deployment does not collect cost, nothing was collected yet, the snapshot is old or could
 * not be read, an account could not be read, or a tag is not an active cost allocation tag.
 *
 * Three rules hold everywhere. A figure that is not known reads "Not available" with the
 * reason beside it, and is never drawn as an amount of zero. A state word this build does not
 * know reads "Not known", never "ok". And where the API sends a sentence of its own (why a
 * state is what it is, what to do about a tag, what a figure covers) that sentence is shown;
 * the sentences here stand in only when it sends none.
 *
 * Pure, so every state is unit tested. Times are formatted by the caller's `when`.
 */

export const NOT_AVAILABLE = 'Not available';
export const NOT_KNOWN = 'Not known';

/** Formats a time for display. The page passes its own formatter; a test passes the identity. */
export type When = (iso: string) => string;
const asSent: When = (iso) => iso;

function text(value: unknown): string {
  return typeof value === 'string' ? value.trim() : '';
}

function word(value: unknown): string {
  return text(value).toLowerCase();
}

function amount(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

function wholeNumber(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0 ? Math.floor(value) : null;
}

function listOf<T>(value: readonly T[] | null | undefined): T[] {
  return Array.isArray(value) ? value.filter((entry): entry is T => typeof entry === 'object' && entry !== null) : [];
}

function wordsOf(value: readonly unknown[] | null | undefined): string[] {
  return Array.isArray(value) ? value.map(text).filter(Boolean) : [];
}

/** A lookup that reads only the map's own keys: a word such as `constructor` finds nothing. */
function own<T>(map: Record<string, T>, key: string): T | undefined {
  return Object.prototype.hasOwnProperty.call(map, key) ? map[key] : undefined;
}

/** "a", "a and b", "a, b and c". */
function listed(items: readonly string[]): string {
  if (items.length <= 1) return items[0] ?? '';
  return `${items.slice(0, -1).join(', ')} and ${items[items.length - 1]}`;
}

/** A sentence the API sent, fit to show: closed with a full stop, and with any account id masked. Empty when it sent none. */
function sentence(value: unknown): string {
  return asSentence(maskAccountIds(text(value)));
}

/**
 * An account id as the portal shows one: its last four digits after four dots. The API masks
 * the id itself, with asterisks; a full id, should one arrive, is masked here.
 */
export function maskedAccount(value: unknown): string {
  const sent = text(value);
  const starred = /^\*+(\d{4})$/.exec(sent);
  return starred ? `••••${starred[1]}` : maskAccountIds(sent);
}

// --- Amounts --------------------------------------------------------------------------------

/**
 * An amount for display, or null when there is none: the caller then says why. US dollars
 * read `$1,234.56`; another currency reads `1,234.56 EUR`. An amount that is not zero and
 * would round to zero is said to be less than a cent, so that it is not read as nothing.
 */
export function money(value: unknown, currency?: string | null): string | null {
  const n = amount(value);
  if (n === null) return null;
  const code = text(currency).toUpperCase() || 'USD';
  const unit = (figure: string) => (code === 'USD' ? `$${figure}` : `${figure} ${code}`);
  const size = Math.abs(n);
  if (size > 0 && size < 0.005) return `${n < 0 ? 'a credit of less than' : 'less than'} ${unit('0.01')}`;
  const figure = size.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  return `${n < 0 ? '-' : ''}${unit(figure)}`;
}

/** An amount, or "Not available". Never `$0.00` for an amount that was not sent. */
export function moneyOrNot(value: unknown, currency?: string | null): string {
  return money(value, currency) ?? NOT_AVAILABLE;
}

/** A percentage with at most one decimal, or null when there is none. */
export function percent(value: unknown): string | null {
  const n = amount(value);
  return n === null ? null : `${Math.round(n * 10) / 10}%`;
}

// --- The state of the snapshot ---------------------------------------------------------------

export type CostState = 'ok' | 'stale' | 'disabled' | 'never_collected' | 'snapshot_unreadable';
const COST_STATES: readonly string[] = ['ok', 'stale', 'disabled', 'never_collected', 'snapshot_unreadable'];

/** Narrows the state of the cost overview. Null for a word this build does not know, a missing one included. */
export function costState(raw: unknown): CostState | null {
  const state = word(raw);
  return COST_STATES.includes(state) ? (state as CostState) : null;
}

/** How often the collector runs, inside a sentence. Empty when the API did not say. */
function everyHours(hours: unknown): string {
  const n = wholeNumber(hours);
  if (n === null || n === 0) return '';
  return n === 1 ? 'every hour' : `every ${n} hours`;
}

export const COST_SOURCE_NOTE =
  'The portal shows billed cost only from a snapshot that a scheduled collector reads from AWS Cost Explorer. Opening a page causes no AWS Cost Explorer request.';

export const COST_DISABLED_TITLE = 'Billed cost is not collected in this deployment';
export const COST_DISABLED_BODY =
  'There is no figure to show, and none is estimated. An operator switches the cost collector on when the portal is deployed (agenticai/portalCost), for the cells whose accounts granted it a cost reader role.';

export const COST_NEVER_TITLE = 'No cost has been collected yet';
export const COST_UNREADABLE_TITLE = 'The stored cost could not be read';
export const COST_UNREADABLE_FALLBACK = 'The API could not read the snapshot its collector stored, so no figure is shown.';
export const COST_UNREADABLE_RETRY = 'Nothing is kept of a read that failed, so asking again reads the snapshot again.';

export interface CostNotice {
  title: string;
  lines: string[];
  /** True when asking again can give another answer: the page then offers Retry under the notice. */
  retry?: boolean;
}

/**
 * What the cost page says in place of figures when there are none to show: cost is not
 * collected here, the collector has not completed a run, or what it stored could not be
 * read. Null for every other state. The API's own sentence comes first when it sends one.
 */
export function summaryNotice(summary: Pick<CostSummary, 'state' | 'detail' | 'interval_hours'>): CostNotice | null {
  const state = costState(summary.state);
  const detail = sentence(summary.detail);
  if (state === 'disabled') return { title: COST_DISABLED_TITLE, lines: [...(detail ? [detail] : []), COST_DISABLED_BODY, COST_SOURCE_NOTE] };
  if (state === 'never_collected') {
    const every = everyHours(summary.interval_hours);
    const fallback = `The collector has not completed a run yet. ${every ? `It runs ${every}` : 'It runs on a schedule'}, and the first figures appear after its first run.`;
    return { title: COST_NEVER_TITLE, lines: [detail || fallback, COST_SOURCE_NOTE] };
  }
  if (state === 'snapshot_unreadable') return { title: COST_UNREADABLE_TITLE, lines: [detail || COST_UNREADABLE_FALLBACK, COST_UNREADABLE_RETRY], retry: true };
  return null;
}

/**
 * The warning above figures that are old, or whose state this build cannot read. Null for a
 * snapshot that is current, and for the states that show no figure at all.
 */
export function summaryWarning(summary: Pick<CostSummary, 'state' | 'detail' | 'collected_at' | 'interval_hours'>, when: When = asSent): string | null {
  const state = costState(summary.state);
  const detail = sentence(summary.detail);
  if (state === 'stale') {
    if (detail) return detail;
    const at = text(summary.collected_at);
    const every = everyHours(summary.interval_hours);
    return [
      at ? `The last collection finished ${when(at)}.` : 'When the last collection finished is not known.',
      `That is more than twice the collector’s interval${every ? ` (it runs ${every})` : ''}, so the figures can be out of date.`,
    ].join(' ');
  }
  if (state === null) {
    const sent = text(summary.state);
    const said = sent ? `The API described the state of the cost data with a word this portal does not know (${sent}).` : 'The API did not say what state the cost data is in.';
    return `${said} What follows is shown as it was sent.${detail ? ` ${detail}` : ''}`;
  }
  return null;
}

/** When the figures were collected and how often they are, as one line. */
export function collectionLine(summary: Pick<CostSummary, 'collected_at' | 'interval_hours'>, when: When = asSent): string {
  const at = text(summary.collected_at);
  const every = everyHours(summary.interval_hours);
  return [at ? `Collected ${when(at)}.` : 'When these figures were collected is not known.', every ? `The collector runs ${every}.` : ''].filter(Boolean).join(' ');
}

/** Said when the API sends no sentence of its own about the lag. */
export const COST_LAG_NOTE = 'AWS Cost Explorer data can be up to 24 hours behind, and the figures of the current month are an estimate.';

export function lagNote(answer: { lag_note?: unknown } | null | undefined): string {
  return sentence(answer?.lag_note) || COST_LAG_NOTE;
}

const METRIC: Record<string, string> = { unblendedcost: 'Unblended cost', blendedcost: 'Blended cost', amortizedcost: 'Amortized cost', netunblendedcost: 'Net unblended cost' };

/** What the amounts are: the metric, the currency and the record types that are left out. */
export function countedLine(summary: Pick<CostSummary, 'metric' | 'currency' | 'excludes'>): string {
  const metric = text(summary.metric);
  const currency = text(summary.currency).toUpperCase();
  const excluded = wordsOf(summary.excludes).map((entry) => entry.toLowerCase());
  const what = `${metric ? (own(METRIC, metric.toLowerCase()) ?? metric) : 'Cost'}${currency ? ` in ${currency}` : ''}.`;
  return excluded.length > 0 ? `${what} Not counted: ${listed(excluded)}.` : what;
}

export const TRUNCATED_NOTE =
  'More tag groups came back than the collector reads or keeps. The tagged cost of the groups that are not listed is in the rows named other.';

/**
 * The API's notes about the answer, for the box above the figures. A note that repeats the
 * sentence of the state is left out: that one is already said, as the notice or the warning.
 * When the answer says that groups were cut and carries no note about it, one is added.
 */
export function summaryNotes(summary: Pick<CostSummary, 'warnings' | 'detail' | 'truncated'>): string[] {
  const detail = sentence(summary.detail);
  const notes = [...new Set(wordsOf(summary.warnings).map(sentence))].filter((note) => note !== detail);
  return summary.truncated === true && notes.length === 0 ? [TRUNCATED_NOTE] : notes;
}

// --- Tags ------------------------------------------------------------------------------------

export interface Badge {
  label: string;
  cls: string;
}

const NEUTRAL = 'bg-slate-100 text-slate-700';
const WARN = 'bg-amber-50 text-amber-900';
const READ_BADGE: Badge = { label: 'Read', cls: 'bg-blue-50 text-blue-800' };
const UNKNOWN_BADGE: Badge = { label: NOT_KNOWN, cls: 'bg-white text-slate-700 border border-dashed border-slate-400' };

export type TagStatus = 'active' | 'inactive' | 'not_seen' | 'unknown';
const TAG_STATUSES: readonly string[] = ['active', 'inactive', 'not_seen', 'unknown'];

/** Narrows a tag status. A word this build does not know, a missing one included, is `unknown`: never `active`. */
export function tagStatus(raw: unknown): TagStatus {
  const status = word(raw);
  return TAG_STATUSES.includes(status) ? (status as TagStatus) : 'unknown';
}

const TAG_BADGE: Record<TagStatus, Badge> = {
  active: { label: 'Active', cls: 'bg-emerald-50 text-emerald-800' },
  inactive: { label: 'Not active', cls: WARN },
  not_seen: { label: 'Not seen by the payer account', cls: NEUTRAL },
  unknown: UNKNOWN_BADGE,
};

export function tagBadge(raw: unknown): Badge {
  return TAG_BADGE[tagStatus(raw)];
}

const TAG_SOURCE: Record<string, string> = {
  payer: 'Read from the payer account',
  inferred: 'Inferred: cost with a value of this tag came back',
  none: 'Not determined: the payer account was not read, and no cost with a value of this tag came back',
};

/** How the status of a tag is known. */
export function tagSourceText(raw: unknown): string {
  return own(TAG_SOURCE, word(raw)) ?? 'Not said';
}

/** What to do about a tag that is not active, when the API sends no sentence of its own. Checked against the AWS Billing documentation. */
export const ACTIVATE_TAG_NOTE =
  'Activate this tag as a cost allocation tag in the payer account. It can take up to 24 hours to take effect, and it applies to cost from then on unless a backfill is requested.';
export const TAG_NOT_SEEN_NOTE =
  'The payer account does not list this tag key yet: a key can take up to 24 hours to appear there. Activate it as a cost allocation tag once it is listed.';
export const TAG_UNKNOWN_NOTE =
  'Either the tag is not activated in the payer account or nothing that carries it has been billed yet. The portal can tell the two apart only where it may read the tag status in the payer account.';
export const TAG_STATUS_ONLY_NOTE = 'No figure is grouped by this tag: only its status is reported.';

const TAG_TO_DO: Record<TagStatus, string | null> = { active: null, inactive: ACTIVATE_TAG_NOTE, not_seen: TAG_NOT_SEEN_NOTE, unknown: TAG_UNKNOWN_NOTE };

export interface TagRow {
  key: string;
  badge: Badge;
  source: string;
  /** What an operator can do, or null for a tag that is active. */
  toDo: string | null;
  /** Since which day the tag is active, and that no figure is grouped by it, where the API says so. */
  notes: string[];
}

/** The tags the cost is grouped by, with the status of each. */
export function tagRows(tags: CostSummary['tags']): TagRow[] {
  return listOf<CostTag>(tags).map((tag) => {
    const status = tagStatus(tag.status);
    const since = text(tag.active_since).slice(0, 10);
    const toDo = status === 'active' ? null : sentence(tag.what_to_do) || TAG_TO_DO[status];
    // The API's sentence for such a tag can say it already; it is then not said a second time.
    const statusOnly = tag.grouped === false && !(toDo ?? '').includes('grouped by this tag');
    return {
      key: text(tag.key) || 'Tag not named',
      badge: TAG_BADGE[status],
      source: tagSourceText(tag.source),
      toDo,
      notes: [
        // The day only. What it means for the figures is the API's to say, and it does, among its notes, when the day is within the two months.
        ...(status === 'active' && since ? [`Active since ${since}.`] : []),
        ...(statusOnly ? [TAG_STATUS_ONLY_NOTE] : []),
      ],
    };
  });
}

/** The status of one tag key among the tags of an answer. Null when the answer does not list the key. */
export function statusOfTag(tags: CostSummary['tags'], key: string): TagStatus | null {
  const tag = listOf<CostTag>(tags).find((entry) => text(entry.key) === key);
  return tag ? tagStatus(tag.status) : null;
}

/** Why no cost is attributed by a tag, as a sentence. Null for a tag that is active. */
export function tagUnavailableReason(key: string, status: TagStatus): string | null {
  if (status === 'active') return null;
  if (status === 'inactive') return `The ${key} tag is not an active cost allocation tag, so no cost is attributed by it.`;
  if (status === 'not_seen') return `The payer account has not seen the ${key} tag yet, so no cost is attributed by it.`;
  return `Whether the ${key} tag is an active cost allocation tag is not known, so no cost is attributed by it.`;
}

// --- Allocation ------------------------------------------------------------------------------

export interface Dimension {
  /** The key of `CostSummary.allocation` and the suffix of its `by_...` rows. */
  id: 'agent' | 'tenant' | 'application' | 'cost_centre';
  label: string;
  /** The tag the dimension groups by, when the API does not name it. */
  tagKey: string;
}

export const DIMENSIONS: readonly Dimension[] = [
  { id: 'agent', label: 'By agent', tagKey: 'agent-id' },
  { id: 'tenant', label: 'By tenant', tagKey: 'tenant-id' },
  { id: 'application', label: 'By application', tagKey: 'application-id' },
  { id: 'cost_centre', label: 'By cost centre', tagKey: 'cost-centre' },
];

/** Said under the split by application: the two splits are meant to look alike. */
export const APPLICATION_NOTE =
  'The blueprint sets the application-id tag to the tenant id, so this split is usually the same as the split by tenant.';

export const COVERAGE_NOTE =
  'Some charges cannot carry a tag, so 100 percent is not the target. An account that also hosts other workloads has more unallocated cost.';

export const NO_FIGURE_COLLECTED = 'No figure was collected.';

interface AllocationState {
  tagKey: string;
  /** True when figures by this tag exist. */
  available: boolean;
  /** Why there is no figure. Null when there is one. */
  reason: string | null;
}

/**
 * Whether figures by a tag exist, and why not when they do not.
 *
 * The API says so with `available`, and the tag list says whether the tag is active. Figures
 * are shown when the API says they exist and the tag list does not say otherwise. An answer
 * that calls a split available beside a tag it lists as not active contradicts itself, and is
 * read as not available. When the API does not send `available` at all, figures are shown
 * only for a tag that is listed as active and has an amount.
 */
function allocationOf(summary: Pick<CostSummary, 'allocation' | 'tags'>, dimension: Dimension): { allocation: CostAllocation | null; state: AllocationState } {
  const sent = summary.allocation && typeof summary.allocation === 'object' ? own(summary.allocation, dimension.id) : undefined;
  const allocation = sent && typeof sent === 'object' ? sent : null;
  const tagKey = text(allocation?.tag_key) || dimension.tagKey;
  const status = statusOfTag(summary.tags, tagKey);
  const says = allocation?.available;
  const available =
    says === true ? status === null || status === 'active' : says === false ? false : status === 'active' && amount(allocation?.allocated_usd) !== null;
  const reason = available ? null : (tagUnavailableReason(tagKey, status ?? 'unknown') ?? `The ${tagKey} tag is active, and no figure was collected for it.`);
  return { allocation, state: { tagKey, available, reason } };
}

/**
 * Cost in tag groups that were not read, as a sentence. It is in neither the allocated nor
 * the unallocated figure, because it is not known whether it carries a value. Null when
 * every group was read, or the API does not say.
 */
export function notReadLine(allocation: Pick<CostAllocation, 'not_read_usd'> | null | undefined, currency?: string | null): string | null {
  const n = amount(allocation?.not_read_usd);
  if (n === null || n <= 0) return null;
  return `A further ${money(n, currency)} is in tag groups that were not read, so it is not known whether it carries a value.`;
}

export interface CostTile {
  key: 'total' | 'allocated' | 'unallocated' | 'coverage';
  heading: string;
  /** The amount or the percentage, or "Not available". */
  figure: string;
  /** False when the figure is "Not available": it is then drawn as words, not as a number. */
  available: boolean;
  /** What the figure covers, or why there is none. */
  lines: string[];
}

function accountsReadLine(accounts: CostSummary['accounts']): string {
  const rows = listOf<CostAccount>(accounts);
  const read = rows.filter((row) => word(row.state) === 'ok').length;
  const failed = rows.length - read;
  if (rows.length === 0) return 'No account was read.';
  if (read === 0) return failed === 1 ? 'The one account gave no figure.' : `None of the ${failed} accounts gave a figure.`;
  const sum = read === 1 ? 'The one account that was read.' : `The sum of the ${read} accounts that were read.`;
  return failed === 0 ? sum : `${sum} ${failed === 1 ? '1 account' : `${failed} accounts`} gave no figure and ${failed === 1 ? 'is' : 'are'} not in it.`;
}

/**
 * The four figures at the top of the cost page: the month to date, what of it is allocated to
 * an agent, what is not, and the coverage. A figure that does not exist reads "Not
 * available" with the reason, never an amount of zero.
 */
export function costTiles(summary: Pick<CostSummary, 'totals' | 'allocation' | 'tags' | 'accounts' | 'month' | 'previous_month' | 'currency'>): CostTile[] {
  const currency = summary.currency;
  const month = text(summary.month);
  const previous = text(summary.previous_month);
  const total = money(summary.totals?.month_to_date_usd, currency);
  const before = money(summary.totals?.previous_month_usd, currency);
  const { allocation, state } = allocationOf(summary, DIMENSIONS[0]);
  const figure = (value: string | null) => (state.available ? value : null);
  const allocated = figure(money(allocation?.allocated_usd, currency));
  const unallocated = figure(money(allocation?.unallocated_usd, currency));
  const coverage = figure(percent(allocation?.coverage_pct));
  const notRead = state.available ? notReadLine(allocation, currency) : null;
  const why = state.reason ?? NO_FIGURE_COLLECTED;
  return [
    {
      key: 'total',
      heading: `Month to date${month ? ` (${month})` : ''}`,
      figure: total ?? NOT_AVAILABLE,
      available: total !== null,
      lines: [accountsReadLine(summary.accounts), `Previous month${previous ? ` (${previous})` : ''}: ${before ?? 'not available'}.`],
    },
    {
      key: 'allocated',
      heading: 'Allocated to an agent',
      figure: allocated ?? NOT_AVAILABLE,
      available: allocated !== null,
      lines: [allocated !== null ? `Cost of the month that carries a value of the ${state.tagKey} tag.` : why],
    },
    {
      key: 'unallocated',
      heading: 'Unallocated',
      figure: unallocated ?? NOT_AVAILABLE,
      available: unallocated !== null,
      lines: unallocated !== null ? [`Cost of the month that carries no value of the ${state.tagKey} tag.`, ...(notRead ? [notRead] : [])] : [why],
    },
    {
      key: 'coverage',
      heading: 'Coverage',
      figure: coverage ?? NOT_AVAILABLE,
      available: coverage !== null,
      lines: coverage !== null ? ['Allocated cost as a share of the month to date.', COVERAGE_NOTE] : [why],
    },
  ];
}

export interface DimensionRow {
  key: string;
  /** The value of the tag, or words when the row carries none, or stands for the rows that are not listed. */
  value: string;
  /** `Agent.id` to link to. Only a row of the split by agent can carry one. */
  agentRef: string | null;
  /** The other columns of the split by agent. Null in every other split. */
  tenant: string | null;
  account: string | null;
  monthToDate: string;
  previousMonth: string;
}

export interface DimensionView {
  id: Dimension['id'];
  label: string;
  tagKey: string;
  available: boolean;
  /** Why the split has no figure. Null when it has. */
  reason: string | null;
  /** Allocated, unallocated and coverage in one sentence. Null when the split has no figure. */
  split: string | null;
  /** A remark on the split, for the split by application. */
  note: string | null;
  rows: DimensionRow[];
  /** Said in place of the table when the split is available and no value was billed. */
  empty: string | null;
}

export const NO_VALUE = 'No value';
/** The row that stands for the tagged cost beyond the rows the collector keeps. */
export const OTHER_ROW = 'Other: the tagged cost of the groups that are not listed';

type AnyRow = {
  value?: unknown;
  agent_tag?: unknown;
  tenant_tag?: unknown;
  account_alias?: unknown;
  agent_ref?: unknown;
  month_to_date_usd?: unknown;
  previous_month_usd?: unknown;
  folded?: unknown;
};

/** One split of the cost: by agent, tenant, application or cost centre. Rows are listed only where figures exist. */
export function dimensionView(
  summary: Pick<CostSummary, 'allocation' | 'tags' | 'by_agent' | 'by_tenant' | 'by_application' | 'by_cost_centre' | 'currency'>,
  id: Dimension['id'],
): DimensionView {
  const dimension = DIMENSIONS.find((entry) => entry.id === id) ?? DIMENSIONS[0];
  const { allocation, state } = allocationOf(summary, dimension);
  const currency = summary.currency;
  const sent: readonly AnyRow[] | null | undefined =
    dimension.id === 'agent' ? summary.by_agent : dimension.id === 'tenant' ? summary.by_tenant : dimension.id === 'application' ? summary.by_application : summary.by_cost_centre;
  const byAgent = dimension.id === 'agent';
  const rows: DimensionRow[] = !state.available
    ? []
    : listOf<AnyRow>(sent).map((row, index) => {
        const value = text(byAgent ? row.agent_tag : row.value);
        const account = text(row.account_alias);
        const folded = row.folded === true;
        return {
          key: `${value}/${account}/${text(row.tenant_tag)}/${index}`,
          // The value of a tag is drawn as it was sent. It is a label somebody chose, and one of
          // twelve digits (a cost centre code) is not an account id: masked, two such values
          // that end alike would read as one. The account column beside it is masked.
          value: folded ? OTHER_ROW : value || NO_VALUE,
          // The row of what is not listed stands for many values, so it names no agent and no tenant.
          agentRef: byAgent && !folded ? text(row.agent_ref) || null : null,
          tenant: byAgent ? (folded ? 'Not listed' : text(row.tenant_tag) || NO_VALUE) : null,
          account: byAgent ? (account ? maskAccountIds(account) : 'Not named') : null,
          monthToDate: moneyOrNot(row.month_to_date_usd, currency),
          previousMonth: moneyOrNot(row.previous_month_usd, currency),
        };
      });
  const coverage = percent(allocation?.coverage_pct);
  const notRead = notReadLine(allocation, currency);
  const split = state.available
    ? `Allocated ${money(allocation?.allocated_usd, currency) ?? 'not available'}, unallocated ${money(allocation?.unallocated_usd, currency) ?? 'not available'}, coverage ${coverage ?? 'not available'}.${notRead ? ` ${notRead}` : ''}`
    : null;
  return {
    id: dimension.id,
    label: dimension.label,
    tagKey: state.tagKey,
    available: state.available,
    reason: state.reason,
    split,
    note: dimension.id === 'application' ? APPLICATION_NOTE : null,
    rows,
    empty: state.available && rows.length === 0 ? `No cost of the two months carries a value of the ${state.tagKey} tag.` : null,
  };
}

// --- Accounts --------------------------------------------------------------------------------

interface StateWording {
  badge: Badge;
  /** Why the account is in that state, when the API sends no sentence. Null for an account that was read. */
  detail: string | null;
}

const ACCOUNT_STATE: Record<string, StateWording> = {
  ok: { badge: READ_BADGE, detail: null },
  role_missing: {
    badge: { label: 'Cost reader not usable', cls: WARN },
    detail: 'The collector could not assume the cost reader role of this account. The account has not deployed the role, or the role does not trust this portal’s collector.',
  },
  // The refusal of AWS Cost Explorer does not say why, so every cause is named.
  cost_explorer_denied: {
    badge: { label: 'Refused by AWS Cost Explorer', cls: WARN },
    detail:
      'The role was assumed and AWS Cost Explorer refused the read. The refusal does not say why: the role lacks the permission, AWS Cost Explorer is not enabled for the account, or the payer account does not let member accounts read it.',
  },
  data_unavailable: { badge: { label: 'No data available', cls: NEUTRAL }, detail: 'AWS Cost Explorer answered that the data of this account is unavailable.' },
  error: { badge: { label: 'Not readable', cls: WARN }, detail: 'The cost of this account could not be read.' },
  not_reached: { badge: { label: 'Not reached by the last run', cls: NEUTRAL }, detail: 'The collector’s run ended before it came to this account. The next run reads it.' },
  not_collected: { badge: { label: 'Not collected yet', cls: NEUTRAL }, detail: 'The collector has not read this account yet. It reads it at its next run.' },
};

export interface AccountRow {
  key: string;
  /** The alias, with the masked account id after it when both were sent. Never a full account id. */
  account: string;
  cells: string;
  badge: Badge;
  /** Why the account gave no figure: the API's sentence, else this module's. Null for an account that was read. */
  detail: string | null;
  /** When the account was read, when the API says. */
  readAt: string | null;
  monthToDate: string;
  previousMonth: string;
}

/** The accounts the collector read or tried to read. An account that was not read shows no amount. */
export function accountRows(summary: Pick<CostSummary, 'accounts' | 'currency'>, when: When = asSent): AccountRow[] {
  return listOf<CostAccount>(summary.accounts).map((row, index) => {
    const state = word(row.state);
    const wording = own(ACCOUNT_STATE, state);
    const alias = maskAccountIds(text(row.account_alias));
    const masked = maskedAccount(row.account);
    const code = text(row.error_code);
    const read = state === 'ok';
    const at = text(row.collected_at);
    const fallback = wording ? (state === 'error' && code ? `Error code: ${maskAccountIds(code)}.` : wording.detail) : 'The API gave a state this portal does not know.';
    return {
      key: `${alias}/${masked}/${index}`,
      // An alias the API made from the id's last four digits says nothing more than the masked id.
      account: alias && masked && !alias.endsWith(masked.slice(-4)) ? `${alias} (${masked})` : alias || masked || 'Account not named',
      cells: wordsOf(row.cells).join(', ') || 'Not said',
      badge: wording?.badge ?? UNKNOWN_BADGE,
      detail: read ? null : sentence(row.detail) || fallback,
      readAt: at ? `Read ${when(at)}.` : null,
      // An amount beside an account that was not read would be read as its cost.
      monthToDate: read ? moneyOrNot(row.month_to_date_usd, summary.currency) : NOT_AVAILABLE,
      previousMonth: read ? moneyOrNot(row.previous_month_usd, summary.currency) : NOT_AVAILABLE,
    };
  });
}

/** The configured accounts from which nothing is collected, as a sentence. Null when there is none. */
export function withoutCostReaderLine(aliases: CostSummary['accounts_without_cost_reader']): string | null {
  const names = wordsOf(aliases).map(maskAccountIds);
  if (names.length === 0) return null;
  return `No cost is collected from ${listed(names)}: ${names.length === 1 ? 'the account has' : 'these accounts have'} no cost reader role.`;
}

// --- Budgets ---------------------------------------------------------------------------------

const BUDGET_STATE: Record<string, Badge> = {
  ok: READ_BADGE,
  not_found: { label: 'No such budget', cls: NEUTRAL },
  not_permitted: { label: 'Not permitted', cls: WARN },
  error: { label: 'Not readable', cls: WARN },
};

export const BUDGET_NOT_FOUND_NOTE = 'The blueprint creates the budget of a cell only when the cell is deployed with a notification address.';

/** Why a budget shows no amount, when the API sends no sentence. Null for a budget that was read. */
function budgetReason(name: string, state: string, code: string): string | null {
  const coded = code ? ` (${maskAccountIds(code)})` : '';
  if (state === 'ok') return null;
  if (state === 'not_found') return `No budget named ${name} exists in the account. ${BUDGET_NOT_FOUND_NOTE}`;
  if (state === 'not_permitted') return `The cost reader role may not read the budget ${name}${coded}.`;
  if (state === 'error') return `The budget ${name} could not be read${coded}.`;
  return `The state of the budget ${name} is not known.`;
}

export interface BudgetRow {
  key: string;
  name: string;
  account: string;
  /** The tenant, with the environment after it when the API names one. */
  tenant: string;
  badge: Badge;
  limit: string;
  actual: string;
  forecast: string;
  used: string;
  /** What the budget counts, and the API's own note; or why there is no amount. */
  notes: string[];
}

/**
 * The sentences beside a budget. One that was read says which tag it counts by, then the
 * API's note (for example that the tag is not active, so that AWS Budgets counts nothing).
 * One that was not read says why: the API's note, else this module's sentence.
 */
function budgetNotes(budget: CostBudget, name: string, state: string): string[] {
  const note = sentence(budget.note);
  if (state !== 'ok') return [note || budgetReason(name, state, text(budget.error_code)) || ''].filter(Boolean);
  const filter = text(budget.filter_tag_key);
  return [...(filter ? [`It counts cost that carries the ${filter} tag.`] : []), ...(note ? [note] : [])];
}

/** The budgets of the cells. A budget that was not read shows no amount. The portal changes no budget. */
export function budgetRows(summary: Pick<CostSummary, 'budgets' | 'currency'>): BudgetRow[] {
  return listOf<CostBudget>(summary.budgets).map((budget, index) => {
    const state = word(budget.state);
    const name = text(budget.name) || 'Budget not named';
    const read = state === 'ok';
    const figure = (value: unknown) => (read ? moneyOrNot(value, summary.currency) : NOT_AVAILABLE);
    const tenant = text(budget.tenant_id);
    const environment = text(budget.environment);
    return {
      key: `${name}/${index}`,
      name,
      account: maskAccountIds(text(budget.account_alias)) || 'Not named',
      tenant: tenant ? (environment ? `${tenant} (${environment})` : tenant) : 'Not said',
      badge: own(BUDGET_STATE, state) ?? UNKNOWN_BADGE,
      limit: figure(budget.limit_usd),
      actual: figure(budget.actual_usd),
      forecast: figure(budget.forecast_usd),
      used: read ? (percent(budget.used_pct) ?? NOT_AVAILABLE) : NOT_AVAILABLE,
      notes: budgetNotes(budget, name, state),
    };
  });
}

/**
 * The budget of an agent's cell as sentences, for the card on the agent's page. It is the
 * cell's budget, not the agent's, and is worded so. Empty when the API sent none.
 */
export function budgetLines(budget: CostBudget | null | undefined, currency?: string | null): string[] {
  if (!budget || typeof budget !== 'object') return [];
  const state = word(budget.state);
  const name = text(budget.name) || 'Budget not named';
  if (state !== 'ok') return budgetNotes(budget, name, state);
  const limit = money(budget.limit_usd, currency);
  const actual = money(budget.actual_usd, currency);
  const used = percent(budget.used_pct);
  const forecast = money(budget.forecast_usd, currency);
  const of = `Budget of this agent’s cell (${name})`;
  const spent =
    actual !== null && limit !== null
      ? `${of}: ${actual} of ${limit} spent${used ? ` (${used})` : ''}.`
      : `${of}: limit ${limit ?? 'not available'}, spent ${actual ?? 'not available'}.`;
  return [forecast !== null ? `${spent} Forecast for the month: ${forecast}.` : spent, ...budgetNotes(budget, name, state)];
}

// --- Tags on the Runtimes --------------------------------------------------------------------

export const RESOURCE_TAGS_NOTE =
  'Counted from the tags on the Runtimes the portal reads, not from billing. A tag on a resource gives a cost figure only once its key is an active cost allocation tag in the payer account.';

export interface TagCoverageView {
  /** How many Runtimes were read, and how many could not be. */
  summary: string;
  rows: { key: string; tagged: string; untagged: string }[];
}

/** How many Runtimes carry each tag. Null when the API sent nothing to count, or no Runtime at all. */
export function tagCoverageView(coverage: ResourceTagCoverage | null | undefined): TagCoverageView | null {
  if (!coverage || typeof coverage !== 'object') return null;
  const readable = wholeNumber(coverage.runtimes_readable);
  const unreadable = wholeNumber(coverage.runtimes_unreadable);
  const byKey = coverage.by_key && typeof coverage.by_key === 'object' ? Object.entries(coverage.by_key) : [];
  const rows = byKey
    .filter(([, counts]) => typeof counts === 'object' && counts !== null)
    .map(([key, counts]) => {
      const tagged = wholeNumber(counts.tagged);
      const untagged = wholeNumber(counts.untagged);
      return { key, tagged: tagged === null ? NOT_KNOWN : String(tagged), untagged: untagged === null ? NOT_KNOWN : String(untagged) };
    });
  if (readable === null && unreadable === null && rows.length === 0) return null;
  const read = readable === null ? 'How many Runtimes were read is not known.' : readable === 1 ? '1 Runtime was read.' : `${readable} Runtimes were read.`;
  const missed = unreadable !== null && unreadable > 0 ? ` ${unreadable === 1 ? '1 Runtime' : `${unreadable} Runtimes`} could not be read and ${unreadable === 1 ? 'is' : 'are'} not counted.` : '';
  // With no Runtime read there is nothing to count per tag: the rows would all read zero.
  return { summary: `${read}${missed}`, rows: readable === 0 ? [] : rows };
}

// --- A refusal of the cost overview ----------------------------------------------------------

export const COST_REFUSED_TITLE = 'The cost overview is not shown to you';
export const COST_REFUSED_POINTER = 'The billed cost of one agent is on the Cost tab of its page.';

/**
 * The API's own refusal of the cost overview: a 403 that carries a sentence. Null for every
 * other failure, a 403 of the gateway or the firewall included, which carry none and are
 * shown as failures with Retry.
 */
export function roleRefusal(cause: unknown): CostNotice | null {
  if (typeof cause !== 'object' || cause === null) return null;
  const { status, detail } = cause as { status?: unknown; detail?: unknown };
  if (status !== 403 || typeof detail !== 'string' || detail.trim() === '') return null;
  return { title: COST_REFUSED_TITLE, lines: [asSentence(detail), COST_REFUSED_POINTER] };
}

// --- The billed cost of one agent ------------------------------------------------------------

export type AgentCostState =
  | 'ok'
  | 'no_spend'
  | 'disabled'
  | 'never_collected'
  | 'snapshot_unreadable'
  | 'no_runtime'
  | 'runtime_not_read'
  | 'no_cost_reader'
  | 'account_unreadable'
  | 'not_attributable'
  | 'untagged'
  | 'tag_not_active'
  | 'tag_status_unknown';

interface AgentStateWording {
  heading: string;
  /** Said when the API sends no sentence of its own. `key` is the tag the cost is attributed by. */
  detail: (key: string) => string;
}

const AGENT_STATE: Record<Exclude<AgentCostState, 'ok'>, AgentStateWording> = {
  // A real answer, and still no amount: nothing was billed, which reads better in words than as a zero.
  no_spend: {
    heading: 'No billed cost for this agent',
    detail: (key) => `The ${key} tag is active, and AWS Cost Explorer returned no cost that carries this agent’s value of it for the current or the previous month.`,
  },
  disabled: {
    heading: COST_DISABLED_TITLE,
    detail: () => 'The portal shows billed cost only from a snapshot that a scheduled collector reads from AWS Cost Explorer, and this deployment has no collector.',
  },
  never_collected: { heading: COST_NEVER_TITLE, detail: () => 'The collector has not completed a run yet. A figure appears after its first run.' },
  snapshot_unreadable: { heading: COST_UNREADABLE_TITLE, detail: () => COST_UNREADABLE_FALLBACK },
  no_runtime: {
    heading: 'No Runtime whose cost could be shown',
    detail: () => 'This agent has no Runtime, so there are no tags to attribute billed cost by.',
  },
  runtime_not_read: {
    heading: 'The tags of the Runtime are not known',
    detail: () => 'The Runtime of this agent could not be read. Billed cost is attributed by the tags of the Runtime, so none can be shown.',
  },
  no_cost_reader: {
    heading: 'No cost reader in this agent’s account',
    detail: () => 'The account of this agent’s Runtime has no cost reader role, so its billed cost is not collected.',
  },
  // Also the answer when the account was read and the agent's own group of cost is not among what was kept.
  account_unreadable: {
    heading: 'This agent’s cost could not be read from its account',
    detail: () => 'The last collection could not read the cost of the account this agent’s Runtime runs in.',
  },
  // The cost under the Runtime's tags could be another tenant's: the API sends no figure, and none is shown.
  not_attributable: {
    heading: 'This agent’s billed cost is not shown to you',
    detail: () =>
      'The account of this agent’s Runtime holds cells of more than one tenant, and a figure is of the whole account. The cost under the tags of this Runtime could be another tenant’s, so it is not shown to you.',
  },
  untagged: {
    heading: 'The Runtime carries no tag to attribute cost by',
    detail: (key) => `Billed cost is attributed to an agent by the ${key} tag, and this agent’s Runtime does not carry one.`,
  },
  tag_not_active: {
    heading: 'The tag is not an active cost allocation tag',
    detail: (key) =>
      `AWS Cost Explorer attributes cost to an agent by the ${key} tag. That tag is not an active cost allocation tag in the payer account, so no figure exists for this agent. Once it is activated, it applies to cost from then on.`,
  },
  tag_status_unknown: {
    heading: 'Not known whether the tag is an active cost allocation tag',
    detail: (key) =>
      `Either the ${key} tag is not activated as a cost allocation tag in the payer account, or nothing that carries it has been billed yet. The two cannot be told apart from this account.`,
  },
};

const AGENT_STATES: readonly string[] = ['ok', ...Object.keys(AGENT_STATE)];

/** Narrows the state of an agent's billed cost. Null for a word this build does not know. */
export function agentCostState(raw: unknown): AgentCostState | null {
  const state = word(raw);
  return AGENT_STATES.includes(state) ? (state as AgentCostState) : null;
}

/**
 * The words of the API that this module has wording for. A test holds each list equal to the
 * API's own, so that a word the API adds is worded here before a page shows it as "Not known".
 */
export const KNOWN_WORDS = {
  summaryStates: COST_STATES,
  accountStates: Object.keys(ACCOUNT_STATE),
  tagStatuses: TAG_STATUSES,
  tagSources: Object.keys(TAG_SOURCE),
  budgetStates: Object.keys(BUDGET_STATE),
  agentStates: AGENT_STATES,
} as const;

export const AGENT_COST_UNKNOWN_HEADING = 'The state of the billed cost is not known';
export const AGENT_COST_UNKNOWN_DETAIL = 'The API gave a state this portal does not know, so no figure is shown.';
export const AGENT_COST_STALE_NOTE = 'This figure is from a collection that is overdue: it is older than twice the collector’s interval.';
export const DEFAULT_AGENT_TAG_KEY = 'agent-id';

/** The two labels that tell the billed figures from the telemetry on an agent's Cost tab. */
export const BILLED_LABEL = 'Billed (AWS Cost Explorer)';
export const USAGE_LABEL = 'Usage (telemetry)';

export interface AgentCostView {
  state: AgentCostState | null;
  /** True only for `ok`: the two amounts are shown. Every other state shows a heading and a sentence instead. */
  figures: boolean;
  /** The state in words. Empty for `ok`. */
  heading: string;
  /**
   * The API's sentence about the answer, else this module's for the state. For `ok` it is
   * what the API says of the figure (for example that other Runtimes carry the same tags), and
   * is empty when the API sends none.
   */
  detail: string;
  /** The labels of the two amounts, with their months when the API names them. */
  monthLabel: string;
  previousLabel: string;
  monthToDate: string;
  previousMonth: string;
  /** Which tags the agent's Runtime carries. Null when they are not known, and when another sentence already names them. */
  tagLine: string | null;
  collected: string | null;
  stale: string | null;
  /** What the figure covers. Shown where a figure, or the absence of cost, is stated. */
  basis: string | null;
  /** How far the figures can lag behind. Said where `basis` is: cost of the last day may not have arrived. */
  lag: string | null;
  daily: { date: string; amount: string }[];
  budget: string[];
}

function defaultBasis(key: string, value: string): string {
  return `Billed cost of the resources that carry ${value ? `${key}=${value}` : `this agent’s ${key} tag`} in the account of this agent’s Runtime. Credits, refunds and tax are left out.`;
}

/**
 * The tags an agent's Runtime carries, as they are said: `agent-id=a and tenant-id=t`. Empty
 * when the first is not known. The values are the tags' own, as sent: a value of twelve digits
 * is a label, not an account id.
 */
function tagPair(cost: Pick<AgentCost, 'tag' | 'tenant_tag'>): string {
  const key = text(cost.tag?.key) || DEFAULT_AGENT_TAG_KEY;
  const value = text(cost.tag?.value);
  if (!value) return '';
  const tenantKey = text(cost.tenant_tag?.key);
  const tenantValue = text(cost.tenant_tag?.value);
  return tenantKey && tenantValue ? `${key}=${value} and ${tenantKey}=${tenantValue}` : `${key}=${value}`;
}

/** The "Billed cost" card of an agent: two amounts when there are some, else the state and why. */
export function agentCostView(cost: AgentCost, when: When = asSent): AgentCostView {
  const state = agentCostState(cost.state);
  const key = text(cost.tag?.key) || DEFAULT_AGENT_TAG_KEY;
  const value = text(cost.tag?.value);
  const figures = state === 'ok';
  const sent = sentence(cost.detail);
  const wording = state !== null && state !== 'ok' ? AGENT_STATE[state] : null;
  const at = text(cost.collected_at);
  const month = text(cost.month);
  const previous = text(cost.previous_month);
  const detail = figures ? sent : sent || (wording ? wording.detail(key) : AGENT_COST_UNKNOWN_DETAIL);
  // What a figure covers matters where one is stated, and where the answer is that nothing was billed.
  const basis = figures || state === 'no_spend' ? sentence(cost.basis) || defaultBasis(key, value) : null;
  const pair = tagPair(cost);
  const named = `${key}=${value}`;
  return {
    state,
    figures,
    heading: figures ? '' : (wording?.heading ?? AGENT_COST_UNKNOWN_HEADING),
    detail,
    monthLabel: `Month to date${month ? ` (${month})` : ''}`,
    previousLabel: `Previous month${previous ? ` (${previous})` : ''}`,
    // An amount beside a state that has none would be read as the agent's cost.
    monthToDate: figures ? moneyOrNot(cost.month_to_date_usd) : NOT_AVAILABLE,
    previousMonth: figures ? moneyOrNot(cost.previous_month_usd) : NOT_AVAILABLE,
    tagLine: pair && !detail.includes(named) && !(basis ?? '').includes(named) ? `Its Runtime carries ${pair}.` : null,
    collected: at ? `Collected ${when(at)}.` : null,
    stale: cost.stale === true ? AGENT_COST_STALE_NOTE : null,
    basis,
    lag: basis ? lagNote(cost) : null,
    daily: figures
      ? listOf<{ date?: unknown; usd?: unknown }>(cost.daily)
          .filter((day) => text(day.date) !== '')
          .map((day) => ({ date: text(day.date), amount: moneyOrNot(day.usd) }))
      : [],
    budget: budgetLines(cost.budget),
  };
}
