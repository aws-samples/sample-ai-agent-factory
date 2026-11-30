// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import type { FleetPostureAccount } from '../api/client';
import { SOURCE_ORDER, sourceKey, sourceName, sourceState, stateBadge, stateDetail, type StateBadge } from './governance/agent-tabs/postureSources';
import { accountLabel } from './governance/inventory';

/**
 * Pure view rules for the "Posture sources" section of the fleet page: for each account the
 * portal reads, which security services could be read there. A service that is off, not
 * granted or not readable is stated as such; a state the API did not send is "Not known".
 */

/** The rows of the answer: a bare array, or a document that holds them under `accounts`. Anything else is no rows. */
export function postureAccounts(data: unknown): FleetPostureAccount[] {
  const held = typeof data === 'object' && data !== null && !Array.isArray(data) ? (data as { accounts?: unknown }).accounts : data;
  return Array.isArray(held) ? held.filter((row): row is FleetPostureAccount => typeof row === 'object' && row !== null && !Array.isArray(row)) : [];
}

/** The state word of one source in a row, whether the states came as a map or as a list. Null when the row does not say. */
export function sourceStateOf(sources: FleetPostureAccount['sources'], key: string): string | null {
  if (Array.isArray(sources)) {
    const entry = sources.find((source) => typeof source === 'object' && source !== null && sourceKey(source.source) === key);
    return typeof entry?.state === 'string' ? entry.state : null;
  }
  if (typeof sources !== 'object' || sources === null) return null;
  const match = Object.entries(sources).find(([source]) => sourceKey(source) === key);
  return match && typeof match[1] === 'string' ? match[1] : null;
}

/** Why one source of a row is in its state, fit to show: an error code alone is labelled as one. Null when the row does not say. */
export function sourceDetailOf(details: FleetPostureAccount['source_details'], key: string): string | null {
  if (typeof details !== 'object' || details === null || Array.isArray(details)) return null;
  const match = Object.entries(details).find(([source]) => sourceKey(source) === key);
  return match && typeof match[1] === 'string' ? stateDetail(match[1]) : null;
}

function wholeNumber(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0 ? Math.floor(value) : null;
}

/**
 * `granted` says what the portal's configuration declares, and that the reads were asked for.
 * It does not say that the cell's reader holds them, so it is never worded as the cell's deed.
 */
export const GRANTED_NOTE = 'The portal’s configuration says that this cell granted the posture reads, so they were asked for.';
/** Added when the reads were asked for and none could be made: the state in which the cell's side is missing. */
export const NONE_READABLE_NOTE = 'None of them could be made. A cell whose reader was not deployed with the grant answers this way.';
export const NOT_GRANTED_NOTE = 'The cell has not granted the portal the posture reads, so nothing was read here.';

/** True when a row names a source that could not be read and none that was read: nothing came back from the cell. */
export function noneReadable(sources: FleetPostureAccount['sources']): boolean {
  const states = SOURCE_ORDER.map((key) => sourceState(sourceStateOf(sources, key)));
  return states.includes('not_readable') && !states.some((state) => state === 'enabled' || state === 'not_enabled');
}

/** Whether the reads were asked for, as a sentence, and whether any could be made. Null when the row does not say. */
export function grantedLine(granted: unknown, sources?: FleetPostureAccount['sources']): string | null {
  if (granted === true) return noneReadable(sources) ? `${GRANTED_NOTE} ${NONE_READABLE_NOTE}` : GRANTED_NOTE;
  if (granted === false) return NOT_GRANTED_NOTE;
  return null;
}

/**
 * The GuardDuty findings of an account and Region, split by whether they name the role of an
 * agent. Null when the row carries neither count, which is the case when GuardDuty was not
 * read. A missing count is left out, never shown as zero.
 *
 * The second count holds the findings that name no agent's role. It is not "the rest of the
 * account": for a caller who reads by tenant (`scoped`) a finding about the role of an agent
 * that caller is not shown is in neither count, and the first sentence says whose agents it counts.
 */
export function findingsLine(row: Pick<FleetPostureAccount, 'findings_attributed' | 'findings_not_attributed'>, scoped = false): string | null {
  const attributed = wholeNumber(row.findings_attributed);
  const others = wholeNumber(row.findings_not_attributed);
  const parts: string[] = [];
  if (attributed !== null) parts.push(`Unarchived GuardDuty findings that name the role of an agent ${scoped ? 'you are shown ' : ''}here: ${attributed}.`);
  if (others !== null) parts.push(`Unarchived GuardDuty findings here that name no agent’s role: ${others}. They are counted against no agent.`);
  return parts.length > 0 ? parts.join(' ') : null;
}

export interface PostureStateCell {
  key: string;
  name: string;
  badge: StateBadge;
  /** Why the source is in that state, when the row says: the API's sentence, or its error code labelled as one. */
  detail: string | null;
}

export interface PostureAccountRow {
  key: string;
  /** The account's alias, else its id masked to the last four digits. Never a full account id. */
  account: string;
  region: string;
  granted: string | null;
  /** The five sources in their fixed order, then GuardDuty AI Protection when the row names it. */
  states: PostureStateCell[];
  findings: string | null;
}

export const AI_PROTECTION_NAME = 'GuardDuty AI Protection';

/** One account as the section shows it. `scoped` is true for an answer that covers the caller's tenants only. */
export function postureAccountRow(row: FleetPostureAccount, index = 0, scoped = false): PostureAccountRow {
  const account = accountLabel({ account_alias: row.account_alias, account_id: row.account_id, agent_arn: null }) || 'Account not named';
  const region = typeof row.region === 'string' ? row.region.trim() : '';
  const states: PostureStateCell[] = SOURCE_ORDER.map((key) => ({
    key,
    name: sourceName(key),
    badge: stateBadge(sourceStateOf(row.sources, key)),
    detail: sourceDetailOf(row.source_details, key),
  }));
  // A feature of the account's GuardDuty, listed under it. Left out when the row does not name it.
  if (typeof row.ai_protection === 'string' && row.ai_protection.trim() !== '') {
    states.splice(1, 0, { key: 'ai_protection', name: AI_PROTECTION_NAME, badge: stateBadge(row.ai_protection), detail: null });
  }
  return {
    key: `${account}/${region}/${index}`,
    account,
    region: region || 'Region not named',
    granted: grantedLine(row.granted, row.sources),
    states,
    findings: findingsLine(row, scoped),
  };
}

/** The accounts of the answer, by account and Region, so the order is stable between loads. */
export function postureAccountRows(data: unknown, scoped = false): PostureAccountRow[] {
  return postureAccounts(data)
    .map((row, index) => postureAccountRow(row, index, scoped))
    .sort((a, b) => a.account.localeCompare(b.account) || a.region.localeCompare(b.region) || a.key.localeCompare(b.key));
}

export const POSTURE_SOURCES_NOTE =
  'A service that is off is not a finding about an agent and raises no risk level. Turning one on is a decision for the owner of the account: the portal enables nothing.';
