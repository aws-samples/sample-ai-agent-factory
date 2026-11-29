// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import type { FleetPostureAccount } from '../api/client';
import { SOURCE_ORDER, sourceKey, sourceName, stateBadge, type StateBadge } from './governance/agent-tabs/postureSources';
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

function wholeNumber(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0 ? Math.floor(value) : null;
}

export const GRANTED_NOTE = 'The cell granted the portal the posture reads.';
export const NOT_GRANTED_NOTE = 'The cell has not granted the portal the posture reads, so nothing was read here.';

/** Whether the cell granted the reads, as a sentence. Null when the row does not say. */
export function grantedLine(granted: unknown): string | null {
  if (granted === true) return GRANTED_NOTE;
  if (granted === false) return NOT_GRANTED_NOTE;
  return null;
}

/**
 * The account's GuardDuty findings, split by whether they name the role of an agent. Null when
 * the row carries neither count, which is the case when GuardDuty was not read. A missing
 * count is left out, never shown as zero.
 */
export function findingsLine(
  row: Pick<FleetPostureAccount, 'findings_attributed' | 'findings_not_attributed' | 'account_findings_not_attributed'>,
): string | null {
  const attributed = wholeNumber(row.findings_attributed);
  // The agent's posture names this count `account_findings_not_attributed`; a row may use either name.
  const others = wholeNumber(row.findings_not_attributed) ?? wholeNumber(row.account_findings_not_attributed);
  const parts: string[] = [];
  if (attributed !== null) parts.push(`Unarchived GuardDuty findings that name the role of an agent here: ${attributed}.`);
  if (others !== null) parts.push(`Other unarchived GuardDuty findings in this account: ${others}. They are counted against no agent.`);
  return parts.length > 0 ? parts.join(' ') : null;
}

export interface PostureStateCell {
  key: string;
  name: string;
  badge: StateBadge;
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

/** One account as the section shows it. */
export function postureAccountRow(row: FleetPostureAccount, index = 0): PostureAccountRow {
  const account = accountLabel({ account_alias: row.account_alias, account_id: row.account_id, agent_arn: null }) || 'Account not named';
  const region = typeof row.region === 'string' ? row.region.trim() : '';
  const states: PostureStateCell[] = SOURCE_ORDER.map((key) => ({ key, name: sourceName(key), badge: stateBadge(sourceStateOf(row.sources, key)) }));
  // A feature of the account's GuardDuty, listed under it. Left out when the row does not name it.
  if (typeof row.ai_protection === 'string' && row.ai_protection.trim() !== '') {
    states.splice(1, 0, { key: 'ai_protection', name: AI_PROTECTION_NAME, badge: stateBadge(row.ai_protection) });
  }
  return {
    key: `${account}/${region}/${index}`,
    account,
    region: region || 'Region not named',
    granted: grantedLine(row.granted),
    states,
    findings: findingsLine(row),
  };
}

/** The accounts of the answer, by account and Region, so the order is stable between loads. */
export function postureAccountRows(data: unknown): PostureAccountRow[] {
  return postureAccounts(data)
    .map((row, index) => postureAccountRow(row, index))
    .sort((a, b) => a.account.localeCompare(b.account) || a.region.localeCompare(b.region) || a.key.localeCompare(b.key));
}

export const POSTURE_SOURCES_NOTE =
  'A service that is off is not a finding about an agent and raises no risk level. Turning one on is a decision for the owner of the account: the portal enables nothing.';
