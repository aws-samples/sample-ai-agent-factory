// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { maskAccountIds } from '../../shared/arnDisplay';

/**
 * The security services the posture reads draw on, and the states a service can be in: their
 * names, their order and their badges. Kept apart from the wording of an agent's tab so that
 * the fleet page, which only lists states, does not carry that wording in the first download.
 *
 * A state is about the service, never about what it found. A word this build does not know,
 * a missing one included, reads "Not known": never "Enabled" and never "Not enabled".
 */

const ERROR_CODE = /^[A-Za-z][A-Za-z0-9.:_-]*$/;

/**
 * Why a source is in its state, as the API sent it and fit to show: an error code alone is
 * labelled as one, a sentence is shown as sent, and an account id in it is masked. Null when
 * the API sent nothing.
 */
export function stateDetail(detail: string | null | undefined): string | null {
  const text = typeof detail === 'string' ? maskAccountIds(detail.trim()) : '';
  if (!text) return null;
  return ERROR_CODE.test(text) ? `Error code: ${text}.` : text;
}

export type SourceState = 'enabled' | 'not_enabled' | 'not_granted' | 'not_readable' | 'not_applicable';

const STATES: readonly string[] = ['enabled', 'not_enabled', 'not_granted', 'not_readable', 'not_applicable'];

/** Narrows a state word. Null for a word this build does not know, a missing one included. */
export function sourceState(raw: string | null | undefined): SourceState | null {
  const word = typeof raw === 'string' ? raw.trim().toLowerCase() : '';
  return STATES.includes(word) ? (word as SourceState) : null;
}

export interface StateBadge {
  label: string;
  cls: string;
}

const NEUTRAL = 'bg-slate-100 text-slate-700';

const STATE_BADGE: Record<SourceState, StateBadge> = {
  // Blue, not green: the service is on and was read. That says nothing about what it found.
  enabled: { label: 'Enabled', cls: 'bg-blue-50 text-blue-800' },
  not_enabled: { label: 'Not enabled', cls: NEUTRAL },
  not_granted: { label: 'Not granted by the cell', cls: NEUTRAL },
  not_readable: { label: 'Not readable', cls: 'bg-amber-50 text-amber-900' },
  not_applicable: { label: 'Not applicable', cls: NEUTRAL },
};

export const STATE_NOT_KNOWN: StateBadge = { label: 'Not known', cls: 'bg-white text-slate-700 border border-dashed border-slate-400' };

/** The badge of a source state. A word this build does not know reads "Not known", never "Enabled". */
export function stateBadge(raw: string | null | undefined): StateBadge {
  const state = sourceState(raw);
  return state ? STATE_BADGE[state] : STATE_NOT_KNOWN;
}

/** The five sources, in the order the cards of an agent and of the fleet page show them. */
export const SOURCE_ORDER: readonly string[] = ['guardduty', 'security_hub', 'inspector', 'access_analyzer', 'config'];

const SOURCE_NAME: Record<string, string> = {
  guardduty: 'Amazon GuardDuty',
  security_hub: 'AWS Security Hub CSPM',
  inspector: 'Amazon Inspector',
  access_analyzer: 'IAM Access Analyzer',
  config: 'AWS Config',
};

/** A source word as a key: trimmed and in lower case. */
export function sourceKey(raw: string | null | undefined): string {
  return typeof raw === 'string' ? raw.trim().toLowerCase() : '';
}

/** A machine word spelled out: `security_lake` reads "Security lake". Empty for an empty word. */
export function spelledOut(word: string): string {
  const text = word.replace(/[_-]+/g, ' ').trim();
  return text ? `${text.charAt(0).toUpperCase()}${text.slice(1)}` : '';
}

/** The service's name. A source this build does not know is shown under its own word. */
export function sourceName(raw: string | null | undefined): string {
  const key = sourceKey(raw);
  // Only the map's own keys are read: a word such as `constructor` finds nothing.
  return Object.prototype.hasOwnProperty.call(SOURCE_NAME, key) ? SOURCE_NAME[key] : spelledOut(key) || 'Unnamed source';
}
