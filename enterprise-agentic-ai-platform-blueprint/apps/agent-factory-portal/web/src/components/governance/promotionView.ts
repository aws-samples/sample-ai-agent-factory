// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import type { PromotionCheck, PromotionToolRow } from '../../api/client';
import { toEnforcementMode } from './cedarPosture';

/**
 * Wording for the pre-promotion check of a tool gateway whose policy engine logs without
 * enforcing. The check reads decision counts; they name no caller, so no verdict here says
 * that promotion is safe. Pure, so every wire state is unit tested.
 */
export interface VerdictView {
  heading: string;
  body: string;
  ring: string;
  dot: string;
}

const VERDICT: Record<string, VerdictView> = {
  clean: {
    heading: 'No call would have been denied',
    body: 'Every decision the policy engine logged in this window was an allow. That covers only the calls that were made: a caller or a tool that was quiet in the window is not covered.',
    ring: 'border-emerald-200/80',
    dot: 'bg-emerald-500',
  },
  would_deny: {
    heading: 'Some calls would have been denied',
    body: 'Enforcing would have blocked calls made in this window. The counts name no caller, so a denial made on purpose by a test cannot be told from a caller that would break. A person has to decide.',
    ring: 'border-rose-200/80',
    dot: 'bg-rose-500',
  },
  no_traffic: {
    heading: 'No tool call was decided in this window',
    body: 'The policy engine logged no decision on a tool call in this window, so the check says nothing about what enforcing would block. Choose a longer window, or check again after the agents have called their tools.',
    ring: 'border-slate-200/70',
    dot: 'bg-slate-400',
  },
  not_applicable: {
    heading: 'Not applicable',
    body: 'The check applies only while the policy engine logs its decisions without enforcing them.',
    ring: 'border-slate-200/70',
    dot: 'bg-slate-300',
  },
  not_readable: {
    heading: 'The decisions could not be read',
    body: 'The decision metrics of this gateway could not be read, so the check has no result. The reader role in the gateway’s account may need to be redeployed with the permission to list metrics.',
    ring: 'border-amber-200/80',
    dot: 'bg-amber-500',
  },
};

export const UNKNOWN_VERDICT: VerdictView = {
  heading: 'Result not known',
  body: 'The API gave a result this portal does not know. Nothing is said about what enforcing would block.',
  ring: 'border-slate-200/70',
  dot: 'bg-slate-300',
};

export function verdictView(verdict: string | null | undefined): VerdictView {
  return VERDICT[(verdict ?? '').trim().toLowerCase()] ?? UNKNOWN_VERDICT;
}

/** The check is offered only for a gateway whose engine logs without enforcing. */
export function offersPromotionCheck(mode: string | null | undefined): boolean {
  return toEnforcementMode(mode) === 'log_only';
}

/** The windows the page offers, in days. The API accepts 1 to 14. */
export const PROMOTION_WINDOWS: { days: number; label: string }[] = [
  { days: 1, label: 'Last day' },
  { days: 7, label: 'Last 7 days' },
  { days: 14, label: 'Last 14 days' },
];
export const DEFAULT_PROMOTION_DAYS = 7;

function count(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

/** A count for a table cell. A missing count is "Not known", never 0. */
export function countText(value: unknown): string {
  const n = count(value);
  return n === null ? 'Not known' : String(n);
}

/** True for a count above zero. A missing count is not one. */
export function isPositive(value: unknown): boolean {
  const n = count(value);
  return n !== null && n > 0;
}

export interface TotalRow {
  label: string;
  /** The count, or "Not known" when the API sent none. A missing count is never shown as 0. */
  value: string;
  /** True for a count that speaks against promotion. */
  alarming: boolean;
}

/**
 * The label of the count of requests that were denied because no policy applied to them: the
 * default denial of an engine that holds permits only. One label for the total and for the
 * per-tool column, so that the total can be traced to a tool.
 */
export const NO_POLICY_LABEL = 'Denied because no policy applies';

/** The four totals of a check, in a fixed order. The labels follow the engine's own metrics. */
export function totalRows(totals: PromotionCheck['totals']): TotalRow[] {
  const row = (label: string, raw: unknown, bad: boolean): TotalRow => ({ label, value: countText(raw), alarming: bad && isPositive(raw) });
  return [
    row('Allow decisions', totals?.allow, false),
    row('Deny decisions', totals?.deny, true),
    row(NO_POLICY_LABEL, totals?.no_determining_policy, true),
    row('Requests a policy could not evaluate', totals?.mismatch_errors, true),
  ];
}

export interface ToolCount {
  /** The count, or "Not known" when the row carries none. A missing count is never shown as 0. */
  text: string;
  /** True for a count that speaks against promotion: a denial above zero. */
  alarming: boolean;
}

/** The three counts of one row of the per-tool table. Both kinds of denial are marked, never the allow count. */
export function toolCounts(tool: Pick<PromotionToolRow, 'allow' | 'deny' | 'no_determining_policy'>): {
  allow: ToolCount;
  deny: ToolCount;
  noPolicy: ToolCount;
} {
  const cell = (raw: unknown, bad: boolean): ToolCount => ({ text: countText(raw), alarming: bad && isPositive(raw) });
  return { allow: cell(tool.allow, false), deny: cell(tool.deny, true), noPolicy: cell(tool.no_determining_policy, true) };
}

/**
 * True when some row says how many of its requests no policy applied to. The column is left
 * out otherwise: an API that does not count them per tool sends no such field, and a column
 * of "Not known" would say nothing.
 */
export function showsNoPolicy(tools: readonly PromotionToolRow[] | null | undefined): boolean {
  return (tools ?? []).some((t) => count(t.no_determining_policy) !== null);
}

/** Said under the totals: what they are, and why the two denial counts are not added up. */
export const TOTALS_NOTE =
  'These are the policy engine’s own counts for the window. A call that no policy applies to may be counted in both denial figures, so do not add them.';

/** True when the totals carry something to show: with a result that has no reading they are left out. */
export function showsCounts(verdict: string | null | undefined): boolean {
  const v = (verdict ?? '').trim().toLowerCase();
  return v === 'clean' || v === 'would_deny' || v === 'no_traffic';
}

/** The operation of a row as the policy engine names it, or words when the API sent none. */
export function operationText(operation: string | null | undefined): string {
  return (operation ?? '').trim() || 'Not said';
}

/** Said under the per-tool table, so that the engine's two operation names can be read. */
export const OPERATION_NOTE =
  'The operation is the policy engine’s own name for a decision: AuthorizeAction decides one action, and PartiallyAuthorizeActions decides several tools in one request.';

/** True when the rows carry an operation at all: the column is left out otherwise. */
export function showsOperation(tools: readonly PromotionToolRow[] | null | undefined): boolean {
  return (tools ?? []).some((t) => (t.operation ?? '').trim() !== '');
}

const SOURCE: Record<string, string> = { ok: 'read', none: 'not available', not_readable: 'not readable' };

/** Where the counts came from, as one sentence. */
export function sourcesText(sources: PromotionCheck['sources']): string {
  const word = (raw: string | null | undefined) => SOURCE[(raw ?? '').trim().toLowerCase()] ?? 'not known';
  return `Decision metrics: ${word(sources?.metrics)}. Per-decision detail from traces: ${word(sources?.spans)}.`;
}

/** The first twelve characters of the check's hash, enough for two people to compare. */
export function shortHash(hash: string | null | undefined): string | null {
  const value = (hash ?? '').trim();
  return /^[0-9a-f]{12,}$/i.test(value) ? value.slice(0, 12) : null;
}

export const PROMOTION_SCOPE_NOTE =
  'The check reads the counts of decisions the policy engine logged. It changes nothing: the mode is defined as code and applied by the pipeline.';
