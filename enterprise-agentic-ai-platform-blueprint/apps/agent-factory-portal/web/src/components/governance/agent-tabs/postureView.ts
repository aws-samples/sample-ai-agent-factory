// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import type { AgentPosture, PostureItem, PostureRuntime, PostureSource } from '../../../api/client';
import { maskAccountIds, maskArn } from '../../shared/arnDisplay';
import { inboundAuthorizerLabel } from '../platformLabels';
import { SOURCE_ORDER, sourceKey, sourceName, sourceState, spelledOut, stateBadge, stateDetail, type StateBadge } from './postureSources';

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
    reads: 'The result of every rule that evaluated this agent’s Runtime, the compliant ones included. They are shown here and raise no risk reason.',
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
/**
 * Said for a source that says more exists than was read, or may exist. Nothing is said about
 * which part was read: the API reads the most severe first for some sources only.
 */
export const TRUNCATED_NOTE = 'More findings can exist than were read, so the counts and the list can be incomplete.';
export const TRUNCATED_RULES_NOTE = 'More rule results can exist than were read, so the count and the list can be incomplete.';
export const NO_CONTROL_EVALUATED_NOTE = 'No control has evaluated this Runtime, so nothing is known of its controls.';
export const NO_RULE_EVALUATED_NOTE = 'No rule has evaluated this Runtime, so nothing is known from its rules.';
export const NOTHING_LISTED_NOTE = 'It lists nothing about this agent.';

/** A value from the API as plain text: trimmed, and empty when it is not a string. */
function plain(text: string | null | undefined): string {
  return typeof text === 'string' ? text.trim() : '';
}

/** A sentence from the API, fit to show: trimmed, with any account id masked. Empty when there is none. */
function sent(text: string | null | undefined): string {
  const said = plain(text);
  return said ? maskAccountIds(said) : '';
}

/** Why a source could not be read: an error code alone is labelled as one, a sentence is shown as sent. */
export const unreadableDetail = stateDetail;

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

/** Added for a caller who reads by tenant: the API leaves such findings out of the count. */
export const NOT_ATTRIBUTED_SCOPED_NOTE = 'A finding about the role of an agent you are not shown is not in this number.';

/**
 * The other findings of the account and Region, which are not about this agent. Null when
 * there is none, or the API sent no count. `scoped` is true for a caller who reads by tenant:
 * the API then counts only among what that caller is shown, so the number is not the
 * account's, and the sentence says what it leaves out.
 */
export function notAttributedLine(source: Pick<PostureSource, 'account_findings_not_attributed'>, scoped = false): string | null {
  const n = wholeNumber(source.account_findings_not_attributed);
  if (n === null || n === 0) return null;
  const line =
    n === 1
      ? '1 other unarchived finding of this account and Region does not name this agent’s role and is not counted here.'
      : `${n} other unarchived findings of this account and Region do not name this agent’s role and are not counted here.`;
  return scoped ? `${line} ${NOT_ATTRIBUTED_SCOPED_NOTE}` : line;
}

/**
 * How many controls (Security Hub CSPM) or rules (AWS Config) have evaluated the Runtime. Null
 * when the API sent no count, and for any other source: its count has no unit this build knows.
 */
export function evaluatedLine(source: Pick<PostureSource, 'source' | 'evaluated'>): string | null {
  const n = wholeNumber(source.evaluated);
  if (n === null) return null;
  const key = sourceKey(source.source);
  if (key === 'security_hub') {
    return n === 0 ? NO_CONTROL_EVALUATED_NOTE : `${n} ${n === 1 ? 'control has' : 'controls have'} evaluated this Runtime.`;
  }
  if (key === 'config') {
    return n === 0 ? NO_RULE_EVALUATED_NOTE : `${n} ${n === 1 ? 'rule has' : 'rules have'} evaluated this Runtime.`;
  }
  return null;
}

const SEVERITIES: readonly string[] = ['critical', 'high', 'medium', 'low'];
const SEVERITY_LABEL: Record<string, string> = { critical: 'Critical', high: 'High', medium: 'Medium', low: 'Low' };
/** What a count is a count of: a severity, or the one thing IAM Access Analyzer and AWS Config count. */
const COUNT_LABEL: Record<string, string> = { ...SEVERITY_LABEL, external_access: 'External access', non_compliant: 'Noncompliant' };

export interface CountCell {
  key: string;
  label: string;
  value: number;
  /** Set for a count above zero that asks for attention. Colour supports the number, never replaces it. */
  tone: 'critical' | 'attention' | null;
}

/**
 * What a source holds about this agent, counted: per severity, most severe first, or under
 * the one key the source counts by. Only what the API counted is listed. Null when nothing was
 * counted: the source is not on, it sent no counts, or nothing has evaluated the Runtime. Null
 * is never shown as zero.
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
      label: own(COUNT_LABEL, key) ?? spelledOut(key),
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
 *
 * A finding's id is what finds it in the service that raised it, so it is shown as it is. Only
 * the account id of an ARN is masked: a run of twelve digits inside an id is part of the id,
 * not an account.
 */
export function itemRows(source: Pick<PostureSource, 'state' | 'items'>, detailsShown: boolean): ItemRow[] {
  if (!detailsShown || sourceState(source.state) !== 'enabled') return [];
  return (Array.isArray(source.items) ? source.items : [])
    .filter((item): item is PostureItem => typeof item === 'object' && item !== null)
    .map((item, index) => {
      const rawType = plain(item.type);
      const rawTitle = plain(item.title);
      const type = sent(item.type);
      const title = sent(item.title) || type || 'Untitled finding';
      const id = plain(item.id) || null;
      // An id that only repeats the title or the type is not shown a second time.
      const repeats = id !== null && (id === rawTitle || id === rawType);
      return {
        key: `${id ?? ''}/${index}`,
        severity: itemSeverity(item.severity),
        title,
        type: type && type !== title ? type : null,
        id: id !== null && !repeats ? maskArn(id) : null,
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

/** What the counts and the list of a source are called. */
export interface ListWording {
  /** The heading over the counts. */
  counts: string;
  /** The name of the list, for its caption and its region. */
  items: string;
  /** The heading of the column that names a row. */
  column: string;
}

/**
 * What a source's counts and list are called. AWS Config lists the result of every rule that
 * evaluated the Runtime, a compliant one too, so they are rule results and not findings.
 */
export function listWording(source: string | null | undefined): ListWording {
  if (sourceKey(source) === 'config') {
    return { counts: 'Rule results for this Runtime', items: `Rule results of ${sourceName(source)} for this Runtime`, column: 'Rule' };
  }
  return { counts: 'Findings about this agent', items: `Findings of ${sourceName(source)} about this agent`, column: 'Finding' };
}

export interface SourceCard {
  key: string;
  name: string;
  badge: StateBadge;
  /** The sentences under the heading, in order. Never empty. */
  lines: string[];
  counts: CountCell[] | null;
  items: ItemRow[];
  wording: ListWording;
}

/**
 * The sentences of one source. What a source that is off says never depends on counts or items.
 * `detailsShown` says whether the caller's role is sent the findings: only then can an empty
 * list be read as "nothing", and only when the source sent no counts that say it already.
 * `scoped` is true for a caller who reads by tenant (see `notAttributedLine`).
 */
export function sourceLines(source: PostureSource, detailsShown = false, scoped = false): string[] {
  const key = sourceKey(source.source);
  const info = known(key);
  const detail = sent(source.detail);
  switch (sourceState(source.state)) {
    case 'enabled': {
      const lines = info ? [info.reads] : [];
      if (detail) lines.push(detail);
      // The API's own sentence about a Runtime nothing has evaluated is not said twice.
      const evaluated = evaluatedLine(source);
      if (evaluated && !(detail && source.evaluated === 0)) lines.push(evaluated);
      const ai = aiProtectionLine(source);
      if (ai) lines.push(ai);
      const others = notAttributedLine(source, scoped);
      if (others) lines.push(others);
      if (source.truncated === true) lines.push(key === 'config' ? TRUNCATED_RULES_NOTE : TRUNCATED_NOTE);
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
export function sourceCard(source: PostureSource, detailsShown: boolean, index = 0, scoped = false): SourceCard {
  return {
    key: `${sourceKey(source.source) || 'source'}/${index}`,
    name: sourceName(source.source),
    badge: stateBadge(source.state),
    lines: sourceLines(source, detailsShown, scoped),
    counts: countCells(source),
    items: itemRows(source, detailsShown),
    wording: listWording(source.source),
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
export function sourceCards(posture: Pick<AgentPosture, 'sources' | 'details_shown'> | null | undefined, scoped = false): SourceCard[] {
  const rank = (source: PostureSource) => {
    const at = SOURCE_ORDER.indexOf(sourceKey(source.source));
    return at === -1 ? SOURCE_ORDER.length : at;
  };
  return (Array.isArray(posture?.sources) ? posture.sources : [])
    .filter((source): source is PostureSource => typeof source === 'object' && source !== null && !Array.isArray(source))
    .map((source, index) => ({ source, index }))
    .sort((a, b) => rank(a.source) - rank(b.source) || sourceKey(a.source.source).localeCompare(sourceKey(b.source.source)) || a.index - b.index)
    .map(({ source, index }) => sourceCard(source, showsDetail(posture), index, scoped));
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
 * The address of a container image with its account ids masked: the one the registry's host
 * name begins with, and one inside the repository's name. The tag and the digest are shown as
 * they are. They are identifiers, and a run of twelve digits inside a digest is not an account.
 */
export function maskImageAddress(value: string): string {
  const at = value.indexOf('@');
  const named = at === -1 ? value : value.slice(0, at);
  // A colon after the last slash opens the tag; one before it belongs to the registry's port.
  const colon = named.indexOf(':', named.lastIndexOf('/') + 1);
  const name = colon === -1 ? named : named.slice(0, colon);
  return `${maskAccountIds(name)}${named.slice(name.length)}${at === -1 ? '' : value.slice(at)}`;
}

/** The authorizer word as a key: trimmed and in upper case, as the API writes it. */
function authorizerKey(authorizer: string | null | undefined): string {
  return typeof authorizer === 'string' ? authorizer.trim().toUpperCase() : '';
}

/** Who authorizes a caller of the Runtime, in words. Not read is "Not known"; a word this build does not know is shown as recorded. */
export function authorizerText(authorizer: string | null | undefined): string {
  const key = authorizerKey(authorizer);
  if (!key) return NOT_KNOWN;
  const label = inboundAuthorizerLabel(key);
  // The label of a word it does not know is the word itself: that one is shown as it was sent.
  return label === key ? (authorizer ?? '').trim() : label;
}

export const POLICY_OPEN = 'A statement allows every principal without a condition';
export const POLICY_NOT_OPEN = 'No statement allows every principal without a condition';
export const POLICY_NOT_READ = 'Not read';
/** With AWS IAM the resource policy is what can let a principal of another account in. */
export const POLICY_OPEN_IAM_NOTE =
  'AWS IAM authorizes the callers of this Runtime. There the resource policy is what can let a principal of another account in, and this statement names every principal.';
/** With a token authorizer the service accepts no other principal, and checks the token before the policy. */
export const POLICY_OPEN_TOKEN_NOTE =
  'The callers of this Runtime present a JSON Web Token, which is checked before this policy is evaluated. On such a Runtime the service accepts no other principal in a statement, so this one lets in no caller without a valid token.';
export const POLICY_OPEN_UNKNOWN_NOTE =
  'How the callers of this Runtime are authorized is not known, so what this statement lets in is not known either.';

export interface ResourcePolicyFact {
  /** What the check found, as a fact. */
  text: string;
  /** What that fact means for this Runtime, given who authorizes its callers. Null when it needs no word. */
  note: string | null;
  /** True only where the API's own rule raises a risk reason: the statement, on a Runtime whose callers AWS IAM authorizes. */
  alarming: boolean;
}

/**
 * The one check the portal makes itself on the Runtime's resource policy. `false` says only
 * that no statement allows every principal without a condition; it is never worded as safe.
 * A value that was not read is "Not read", never "No".
 *
 * What `true` means depends on who authorizes a caller, so it is marked only as the API's own
 * rule marks it: on a Runtime whose callers AWS IAM authorizes. On a Runtime with a token
 * authorizer the service requires that statement, and with an authorizer that was not read
 * nothing is concluded. Neither is drawn as an alarm.
 */
export function resourcePolicyFact(value: boolean | null | undefined, authorizer?: string | null): ResourcePolicyFact {
  if (value === false) return { text: POLICY_NOT_OPEN, note: null, alarming: false };
  if (value !== true) return { text: POLICY_NOT_READ, note: null, alarming: false };
  const how = authorizerKey(authorizer);
  if (how === 'AWS_IAM') return { text: POLICY_OPEN, note: POLICY_OPEN_IAM_NOTE, alarming: true };
  if (how === 'CUSTOM_JWT') return { text: POLICY_OPEN, note: POLICY_OPEN_TOKEN_NOTE, alarming: false };
  return { text: POLICY_OPEN, note: POLICY_OPEN_UNKNOWN_NOTE, alarming: false };
}

/**
 * Said when other Runtimes run as the same role. Null when the role is not shared, or it is not
 * known. `scoped` is true for a caller who reads by tenant: the API then counts only among the
 * agents that caller is shown, and the sentence says so.
 */
export function sharedRoleNote(runtime: Pick<PostureRuntime, 'role_shared_with'> | null | undefined, scoped = false): string | null {
  const n = wholeNumber(runtime?.role_shared_with);
  if (n === null || n === 0) return null;
  const among = scoped ? ' among the agents you are shown' : '';
  const others = n === 1 ? `1 other Runtime${among} runs` : `${n} other Runtimes${among} run`;
  return `${others} as this role. A finding about the role says that its credentials were used, not which Runtime used them.`;
}

export const POSTURE_SCOPE_NOTE =
  'What the security services hold about this agent in the account and Region of its Runtime. The portal only reads them: it enables no service and changes no finding. A finding is cleared in the service that raised it.';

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
