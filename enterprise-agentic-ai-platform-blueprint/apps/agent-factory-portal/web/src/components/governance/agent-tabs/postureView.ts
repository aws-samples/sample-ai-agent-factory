// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import type { AgentPosture, PostureItem, PostureRuntime, PostureSource } from '../../../api/client';
import { maskAccountIds } from '../../shared/arnDisplay';
import { SOURCE_ORDER, sourceKey, sourceName, sourceState, spelledOut, stateBadge, type StateBadge } from './postureSources';

/**
 * Wording for an agent's security posture: what each security service of the agent's account
 * holds about this agent, and whether that service could be read at all.
 *
 * Two things are kept apart everywhere: the state of a source and the findings it holds. A
 * source that is off, not granted or not readable says nothing about the agent, so nothing is
 * counted for it and it is never worded as "no findings". Nothing here offers an action: the
 * portal enables no service and changes no finding. Pure, so every wire state is unit tested.
 */

// The names, the order and the states of the sources are a module of their own, which the
// fleet page shares. They are handed on here so that the tab has one place to import from.
export { SOURCE_ORDER, STATE_NOT_KNOWN, sourceKey, sourceName, sourceState, stateBadge } from './postureSources';
export type { SourceState, StateBadge } from './postureSources';

/** The window of the GuardDuty read, in days. It must equal the window the API reads. */
export const GUARDDUTY_WINDOW_DAYS = 30;

interface SourceSentences {
  /** What is read from the source for one agent, said on the card of a source that is on. */
  reads: string;
  /** Said for a source that is off when the API sends no sentence of its own. */
  off: string;
}

const SENTENCES: Record<string, SourceSentences> = {
  guardduty: {
    reads: `Unarchived findings of the last ${GUARDDUTY_WINDOW_DAYS} days that name the role this agent’s Runtime runs as.`,
    off: 'Amazon GuardDuty is not enabled in this account and Region.',
  },
  security_hub: {
    reads: 'Findings of its controls on this agent’s Runtime.',
    off: 'AWS Security Hub CSPM is not enabled in this account and Region.',
  },
  inspector: {
    reads: 'Active vulnerability findings for the container image of this agent’s Runtime.',
    off: 'The container image of this agent’s Runtime is not covered by Amazon Inspector.',
  },
  access_analyzer: {
    reads: 'Active external-access findings on the role this agent’s Runtime runs as. An analyzer in another account is not read.',
    off: 'No external-access analyzer was found in this account and Region. An analyzer in another account is not read.',
  },
  config: {
    reads: 'The results of its rules for this agent’s Runtime. They are shown here and raise no risk reason.',
    off: 'AWS Config is not recording in this account and Region.',
  },
};

/** A lookup that reads only the map's own keys: a word such as `constructor` finds nothing. */
function own<T>(map: Record<string, T>, key: string): T | undefined {
  return Object.prototype.hasOwnProperty.call(map, key) ? map[key] : undefined;
}

function known(key: string): SourceSentences | null {
  return own(SENTENCES, key) ?? null;
}

export const NOT_ENABLED_DECISION =
  'Turning it on is a decision for the owner of the account. The portal enables no service, and a service that is off raises no risk reason.';
export const NOT_ENABLED_FALLBACK = 'This service is not enabled in this account and Region.';
export const NOT_GRANTED_NOTE = 'The agent’s cell has not granted the portal the posture reads, so this source was not read.';
export const NOT_GRANTED_DECISION = 'Granting them is a decision for the owner of the cell.';
export const NOT_READABLE_NOTE = 'This source could not be read, so nothing is said about this agent from it.';
export const NOT_APPLICABLE_NOTE = 'This source does not apply to this agent.';
export const UNKNOWN_STATE_NOTE = 'The API gave a state this portal does not know, so nothing is said about this source.';
export const TRUNCATED_NOTE = 'More findings exist than were read. The most severe were read first, so the counts and the list can be incomplete.';
export const NO_CONTROL_EVALUATED_NOTE = 'No control has evaluated this Runtime, so nothing is known of its controls.';
export const NOTHING_LISTED_NOTE = 'It lists nothing about this agent.';

/** A sentence from the API, fit to show: trimmed, with any account id masked. Empty when there is none. */
function sent(text: string | null | undefined): string {
  return typeof text === 'string' && text.trim() !== '' ? maskAccountIds(text.trim()) : '';
}

const ERROR_CODE = /^[A-Za-z][A-Za-z0-9.:_-]*$/;

/** Why a source could not be read: an error code alone is labelled as one, a sentence is shown as sent. */
export function unreadableDetail(detail: string | null | undefined): string | null {
  const text = sent(detail);
  if (!text) return null;
  return ERROR_CODE.test(text) ? `Error code: ${text}.` : text;
}

const AI_PROTECTION_FINDINGS = 'anomalous model invocation, cost harvesting, direct prompt injection';

/**
 * The state of GuardDuty AI Protection, for a GuardDuty that is on and says so. Null otherwise.
 * It is a feature of the account, not a fact about this agent.
 */
export function aiProtectionLine(source: Pick<PostureSource, 'source' | 'state' | 'features'>): string | null {
  if (sourceKey(source.source) !== 'guardduty' || sourceState(source.state) !== 'enabled') return null;
  const features = source.features;
  const raw = typeof features === 'object' && features !== null ? features.ai_protection : null;
  if (typeof raw !== 'string' || raw.trim() === '') return null;
  const state = sourceState(raw);
  if (state === 'enabled') {
    return `AI Protection is enabled: Amazon GuardDuty can raise its AI Protection findings (${AI_PROTECTION_FINDINGS}) in this account.`;
  }
  if (state === 'not_enabled') {
    return `AI Protection is not enabled, so Amazon GuardDuty raises none of its AI Protection findings (${AI_PROTECTION_FINDINGS}) in this account. Turning it on is a decision for the owner of the account.`;
  }
  return 'Whether AI Protection is enabled is not known.';
}

function wholeNumber(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0 ? Math.floor(value) : null;
}

/** The account's findings that are not about this agent. Null when there is none, or the API sent no count. */
export function notAttributedLine(source: Pick<PostureSource, 'account_findings_not_attributed'>): string | null {
  const n = wholeNumber(source.account_findings_not_attributed);
  if (n === null || n === 0) return null;
  return n === 1
    ? '1 other unarchived finding of this account does not name this agent’s role and is not counted here.'
    : `${n} other unarchived findings of this account do not name this agent’s role and are not counted here.`;
}

/** How many controls have evaluated the Runtime. Null when the API sent no count. */
export function evaluatedLine(source: Pick<PostureSource, 'evaluated'>): string | null {
  const n = wholeNumber(source.evaluated);
  if (n === null) return null;
  if (n === 0) return NO_CONTROL_EVALUATED_NOTE;
  return `${n} ${n === 1 ? 'control has' : 'controls have'} evaluated this Runtime.`;
}

const SEVERITIES: readonly string[] = ['critical', 'high', 'medium', 'low'];
const SEVERITY_LABEL: Record<string, string> = { critical: 'Critical', high: 'High', medium: 'Medium', low: 'Low' };

export interface CountCell {
  key: string;
  label: string;
  value: number;
  /** Set for a count above zero that asks for attention. Colour supports the number, never replaces it. */
  tone: 'critical' | 'attention' | null;
}

/**
 * The findings of a source about this agent, per severity, most severe first. Only the
 * severities the API counted are listed. Null when nothing was counted: the source is not on,
 * it sent no counts, or no control has evaluated the Runtime. Null is never shown as zero.
 */
export function countCells(source: Pick<PostureSource, 'state' | 'counts' | 'evaluated'>): CountCell[] | null {
  if (sourceState(source.state) !== 'enabled') return null;
  if (source.evaluated === 0) return null;
  const counts = source.counts;
  if (!counts || typeof counts !== 'object' || Array.isArray(counts)) return null;
  const read = Object.entries(counts)
    .map(([key, value]) => [key.trim().toLowerCase(), wholeNumber(value)] as const)
    .filter((entry): entry is readonly [string, number] => entry[0] !== '' && entry[1] !== null);
  if (read.length === 0) return null;
  const rank = (key: string) => (SEVERITIES.includes(key) ? SEVERITIES.indexOf(key) : SEVERITIES.length);
  return read
    .sort((a, b) => rank(a[0]) - rank(b[0]) || a[0].localeCompare(b[0]))
    .map(([key, value]) => ({
      key,
      label: own(SEVERITY_LABEL, key) ?? spelledOut(key),
      value,
      tone: value > 0 && (key === 'critical' || key === 'high') ? 'critical' : value > 0 && key === 'medium' ? 'attention' : null,
    }));
}

/** A finding's severity in words. One the source did not rate reads "Not rated". */
export function itemSeverity(severity: string | null | undefined): string {
  const word = typeof severity === 'string' ? severity.trim() : '';
  if (!word) return 'Not rated';
  return own(SEVERITY_LABEL, word.toLowerCase()) ?? spelledOut(word.toLowerCase());
}

const MATCHED_ON: Record<string, string> = {
  execution_role: 'The role the Runtime runs as',
  runtime: 'The Runtime',
  runtime_arn: 'The Runtime',
  container_image: 'The Runtime’s container image',
};

/** What ties a finding to this agent, in words. Null when the API did not say. */
export function matchedOnText(matchedOn: string | null | undefined): string | null {
  const key = sourceKey(matchedOn);
  if (!key) return null;
  return own(MATCHED_ON, key) ?? spelledOut(key);
}

export interface ItemRow {
  key: string;
  severity: string;
  title: string;
  /** The source's own type, when it adds to the title. */
  type: string | null;
  /** The finding's id, when it adds to the title and the type. */
  id: string | null;
  status: string | null;
  updatedAt: string | null;
  matchedOn: string | null;
}

/**
 * The findings of a source as table rows. Only for a source that is on, and only when the API
 * says the caller's role is shown detail: the page never lists more than the API says it sent.
 */
export function itemRows(source: Pick<PostureSource, 'state' | 'items'>, detailsShown: boolean): ItemRow[] {
  if (!detailsShown || sourceState(source.state) !== 'enabled') return [];
  return (Array.isArray(source.items) ? source.items : [])
    .filter((item): item is PostureItem => typeof item === 'object' && item !== null)
    .map((item, index) => {
      const type = sent(item.type);
      const title = sent(item.title) || type || 'Untitled finding';
      const id = typeof item.id === 'string' && item.id.trim() !== '' ? item.id.trim() : null;
      const shownId = id ? maskAccountIds(id) : null;
      return {
        key: `${id ?? ''}/${index}`,
        severity: itemSeverity(item.severity),
        title,
        type: type && type !== title ? type : null,
        // An id that only repeats the title or the type is not shown a second time.
        id: shownId && shownId !== title && shownId !== type ? shownId : null,
        status: sent(item.status) || null,
        updatedAt: typeof item.updated_at === 'string' && item.updated_at.trim() !== '' ? item.updated_at : null,
        matchedOn: matchedOnText(item.matched_on),
      };
    });
}

/** True when some row carries a status: the column is left out otherwise. */
export function showsStatus(rows: readonly ItemRow[]): boolean {
  return rows.some((row) => row.status !== null);
}

export interface SourceCard {
  key: string;
  name: string;
  badge: StateBadge;
  /** The sentences under the heading, in order. Never empty. */
  lines: string[];
  counts: CountCell[] | null;
  items: ItemRow[];
}

/**
 * The sentences of one source. What a source that is off says never depends on counts or items.
 * `detailsShown` says whether the caller's role is sent the findings: only then can an empty
 * list be read as "nothing", and only when the source sent no counts that say it already.
 */
export function sourceLines(source: PostureSource, detailsShown = false): string[] {
  const info = known(sourceKey(source.source));
  const detail = sent(source.detail);
  switch (sourceState(source.state)) {
    case 'enabled': {
      const lines = info ? [info.reads] : [];
      if (detail) lines.push(detail);
      // The API's own sentence about a Runtime no control has evaluated is not said twice.
      const evaluated = evaluatedLine(source);
      if (evaluated && !(detail && source.evaluated === 0)) lines.push(evaluated);
      const ai = aiProtectionLine(source);
      if (ai) lines.push(ai);
      const others = notAttributedLine(source);
      if (others) lines.push(others);
      if (source.truncated === true) lines.push(TRUNCATED_NOTE);
      const nothingListed = detailsShown && Array.isArray(source.items) && source.items.length === 0;
      if (nothingListed && source.evaluated !== 0 && countCells(source) === null) lines.push(NOTHING_LISTED_NOTE);
      return lines.length > 0 ? lines : ['This source is on and was read.'];
    }
    case 'not_enabled':
      return [detail || info?.off || NOT_ENABLED_FALLBACK, NOT_ENABLED_DECISION];
    case 'not_granted':
      return [detail || NOT_GRANTED_NOTE, NOT_GRANTED_DECISION];
    case 'not_readable': {
      const why = unreadableDetail(source.detail);
      return why ? [NOT_READABLE_NOTE, why] : [NOT_READABLE_NOTE];
    }
    case 'not_applicable':
      return [detail || NOT_APPLICABLE_NOTE];
    default:
      return detail ? [UNKNOWN_STATE_NOTE, detail] : [UNKNOWN_STATE_NOTE];
  }
}

/** Everything one source card shows. */
export function sourceCard(source: PostureSource, detailsShown: boolean, index = 0): SourceCard {
  return {
    key: `${sourceKey(source.source) || 'source'}/${index}`,
    name: sourceName(source.source),
    badge: stateBadge(source.state),
    lines: sourceLines(source, detailsShown),
    counts: countCells(source),
    items: itemRows(source, detailsShown),
  };
}

/** True when the API says the caller's role is sent the findings, the role and the image. Only `true` counts. */
export function showsDetail(document: { details_shown?: unknown } | null | undefined): boolean {
  return document?.details_shown === true;
}

/**
 * One card per source the API sent: the five known ones in a fixed order, then any other by
 * name. A source the API did not send gets no card, because nothing is known of it.
 */
export function sourceCards(posture: Pick<AgentPosture, 'sources' | 'details_shown'> | null | undefined): SourceCard[] {
  const rank = (source: PostureSource) => {
    const at = SOURCE_ORDER.indexOf(sourceKey(source.source));
    return at === -1 ? SOURCE_ORDER.length : at;
  };
  return (Array.isArray(posture?.sources) ? posture.sources : [])
    .filter((source): source is PostureSource => typeof source === 'object' && source !== null && !Array.isArray(source))
    .map((source, index) => ({ source, index }))
    .sort((a, b) => rank(a.source) - rank(b.source) || sourceKey(a.source.source).localeCompare(sourceKey(b.source.source)) || a.index - b.index)
    .map(({ source, index }) => sourceCard(source, showsDetail(posture), index));
}

export const NOT_KNOWN = 'Not known';
export const NOT_SHOWN = 'Not shown to your role';

/** What a name the API keeps for the detail roles reads when it is not sent. */
export function withheldText(detailsShown: boolean): string {
  return detailsShown ? NOT_KNOWN : NOT_SHOWN;
}

/** What the Runtime is deployed from. */
export function artifactText(artifact: string | null | undefined): string {
  const key = sourceKey(artifact);
  if (key === 'code') return 'Code';
  if (key === 'container') return 'Container image';
  return spelledOut(key) || NOT_KNOWN;
}

/** The Runtime's network mode. It is a fact, and no risk reason is drawn from it here. */
export function networkModeText(mode: string | null | undefined): string {
  const word = typeof mode === 'string' ? mode.trim() : '';
  if (!word) return NOT_KNOWN;
  if (word.toUpperCase() === 'PUBLIC') return 'Public';
  if (word.toUpperCase() === 'VPC') return 'VPC';
  return word;
}

/**
 * The one check the portal makes itself on the Runtime's resource policy. `false` says only
 * that no statement allows every principal without a condition; it is never worded as safe.
 * A value that was not read is "Not read", never "No".
 */
export function resourcePolicyFact(value: boolean | null | undefined): { text: string; alarming: boolean } {
  if (value === true) return { text: 'A statement allows every principal without a condition', alarming: true };
  if (value === false) return { text: 'No statement allows every principal without a condition', alarming: false };
  return { text: 'Not read', alarming: false };
}

/** Said when other Runtimes run as the same role. Null when the role is not shared, or it is not known. */
export function sharedRoleNote(runtime: Pick<PostureRuntime, 'role_shared_with'> | null | undefined): string | null {
  const n = wholeNumber(runtime?.role_shared_with);
  if (n === null || n === 0) return null;
  return `${n === 1 ? '1 other Runtime runs' : `${n} other Runtimes run`} as this role. A finding about the role says that its credentials were used, not which Runtime used them.`;
}

export const POSTURE_SCOPE_NOTE =
  'What the security services of this agent’s account hold about this agent. The portal only reads them: it enables no service and changes no finding. A finding is cleared in the service that raised it.';

/** The roles the API sends the findings, the role and the image to. It must name the API's own list. */
export const POSTURE_DETAIL_NOTE =
  'The findings themselves, the role and the container image are shown to the security, platform and SRE roles. You are shown the state of each source and its counts.';

export const POSTURE_STALE_NOTE = 'A finding that was archived or resolved since then can stay listed for a few minutes.';

export const POSTURE_NOT_READABLE_HEADING = 'The security posture of this agent could not be read';
export const POSTURE_NOT_READABLE_FALLBACK = 'The API did not say why.';

/** Why nothing could be read for this agent, in the API's sentence. Null when the posture was read. */
export function notReadableText(posture: Pick<AgentPosture, 'readable' | 'detail'>): string | null {
  if (posture.readable !== false) return null;
  return sent(posture.detail) || POSTURE_NOT_READABLE_FALLBACK;
}

const POSTURE_REASON_CODES: ReadonlySet<string> = new Set(['RESOURCE_POLICY_PUBLIC', 'ROLE_EXTERNAL_ACCESS']);
const POSTURE_REASON_FAMILIES: readonly string[] = ['THREAT_FINDING_', 'CONTROL_FAILED_', 'IMAGE_VULNERABILITY_'];

/** True for a risk reason that comes from the posture reads: its detail is on the Security posture tab. */
export function isPostureReason(code: string | null | undefined): boolean {
  const word = typeof code === 'string' ? code.trim().toUpperCase() : '';
  return POSTURE_REASON_CODES.has(word) || POSTURE_REASON_FAMILIES.some((family) => word.startsWith(family) && word.length > family.length);
}

/** Said when the agent's cell granted none of the posture reads: one sentence, not one per service. */
export const NOT_GRANTED_GAP = 'This level draws on no security service: the agent’s cell has not granted the portal the posture reads.';

/**
 * Said under an agent's risk reasons when a security service could not be drawn on: the level
 * rests only on what was read. Null when the API sent no states, or every source was read (a
 * source that does not apply leaves no gap).
 */
export function postureGapLine(sources: unknown): string | null {
  if (typeof sources !== 'object' || sources === null || Array.isArray(sources)) return null;
  const rank = (key: string) => (SOURCE_ORDER.includes(key) ? SOURCE_ORDER.indexOf(key) : SOURCE_ORDER.length);
  const states = Object.entries(sources as Record<string, unknown>)
    .map(([source, state]) => ({ key: sourceKey(source), state: sourceState(typeof state === 'string' ? state : null), raw: state }))
    .filter(({ key }) => key !== '');
  const gaps = states.filter(({ state }) => state !== 'enabled' && state !== 'not_applicable');
  if (gaps.length === 0) return null;
  // A cell that did not opt in: every service is in the same state for the same reason.
  if (gaps.length === states.length && gaps.every(({ state }) => state === 'not_granted')) return NOT_GRANTED_GAP;
  const named = gaps
    .sort((a, b) => rank(a.key) - rank(b.key) || a.key.localeCompare(b.key))
    .map(({ key, raw }) => `${sourceName(key)} (${stateBadge(typeof raw === 'string' ? raw : null).label.toLowerCase()})`);
  return `This level rests only on what could be read. Not read for this agent: ${named.join(', ')}.`;
}
