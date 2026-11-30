// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import type { AgentDataAccess, DataComparison, DataFinding, DataStore, ObservedGuardrail, ObservedMemory } from '../../../api/client';
import { maskAccountIds } from '../../shared/arnDisplay';
import { reasonText, severityLabel } from '../inventory';
import { shownNotes } from '../toolAccessView';

/**
 * Wording for an agent's data access: what its registration declares, beside what the identity
 * policies of the role its Runtime runs as allow it to reach.
 *
 * The observed side is an upper bound read from Allow statements, so the page always says what
 * was not evaluated. A value that was not read is "Not known" or "Not read", never "None" and
 * never zero. Pure, so every wire state is unit tested.
 */
type Observed = NonNullable<AgentDataAccess['observed']>;

export const NOT_KNOWN = 'Not known';
/**
 * A name the API did not send to this caller. Not "to your role": an approver is sent the
 * names for some agents and not for others, so the role alone does not decide it.
 */
export const NOT_SHOWN = 'Not shown to you';
export const NONE_DECLARED = 'None declared';

export const DATA_ACCESS_SCOPE_NOTE =
  'What the agent’s registration declares about data, beside what the role its Runtime runs as is allowed to reach. The portal reads policies, tags and settings only. It never reads an object, a document, a memory event or a secret.';

export const UPPER_BOUND_NOTE = 'It is an upper bound: what the policies allow, not what the agent did.';

export const DEFAULT_BASIS = 'the identity policies of the role the Runtime runs as';

/**
 * The roles the API sends the names of the role and of the stores to, for every agent. With
 * `DATA_ACCESS_DETAIL_BY_TENANT_ROLES` it must be the API's own list
 * (`DATA_ACCESS_DETAIL_ROLES` in `api/portal_api/authorities.py`); a test holds the two equal.
 */
export const DATA_ACCESS_DETAIL_ROLES: readonly string[] = ['security', 'platform', 'sre'];

/**
 * The roles the API sends those names to only for an agent every tenant of which the
 * caller's groups hold: the agents whose registration an approver may decide on. What the
 * caller reads plays no part, so an approver who is shown an agent through another group is
 * not sent its names for that.
 */
export const DATA_ACCESS_DETAIL_BY_TENANT_ROLES: readonly string[] = ['approver'];

/** Who is shown the names of the role and of the stores. Said to a caller who is not. */
export const DATA_ACCESS_DETAIL_NOTE =
  'The names of the role and of the stores are shown to the security, platform and SRE roles for every agent, and to an approver only where the approver’s groups hold every tenant of the agent. Being shown an agent is not enough for that. You are shown what is declared, the findings and how many stores of each kind the role can reach.';

export const DATA_ACCESS_RISK_NOTE =
  'These findings are worked out for this tab and for the evidence document, from what was last read of the role. They are not part of the agent’s risk level.';

/** How long the API keeps what it read of a role, in minutes. It must equal the API's own lifetime of that read. */
export const DATA_ACCESS_KEPT_MINUTES = 15;

/**
 * Said beside the time of the answer. That time is when the role was read, not when the tab
 * was opened: what was read is kept and served again, so the page can lag behind a change.
 */
export const DATA_ACCESS_STALE_NOTE = `What is read of the role is kept for up to ${DATA_ACCESS_KEPT_MINUTES} minutes, so a finding whose cause was removed in that time can stay listed, and a new cause may not show yet.`;

export const DATA_ACCESS_NOT_READABLE_HEADING = 'What this agent’s role can reach could not be read';
export const DATA_ACCESS_NOT_READABLE_FALLBACK = 'The API did not say why.';

/** Said when the API lists no limit of its own. The comparison never covers these. */
export const DEFAULT_LIMITS: readonly string[] = [
  'Deny statements, conditions, permissions boundaries and organization policies were not evaluated.',
  'Resource policies of the stores and session policies were not evaluated.',
  'Data reached by a tool behind the Tool Gateway is reached with the tool’s identity and is not listed.',
];

function text(value: unknown): string {
  return typeof value === 'string' ? value.trim() : '';
}

function wholeNumber(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0 ? Math.floor(value) : null;
}

/** A lookup that reads only the map's own keys: a word such as `constructor` finds nothing. */
function own<T>(map: Record<string, T>, key: string): T | undefined {
  return Object.prototype.hasOwnProperty.call(map, key) ? map[key] : undefined;
}

function spelledOut(word: string): string {
  const words = word.replace(/[_-]+/g, ' ').trim().toLowerCase();
  return words ? `${words.charAt(0).toUpperCase()}${words.slice(1)}` : '';
}

/** True when the API says the caller's role is sent the names of the role and the stores. Only `true` counts. */
export function showsDetail(document: { details_shown?: unknown } | null | undefined): boolean {
  return document?.details_shown === true;
}

/** What a name the API keeps for the detail roles reads when it is not sent. */
export function withheldText(detailsShown: boolean): string {
  return detailsShown ? NOT_KNOWN : NOT_SHOWN;
}

/** Why nothing could be read for this agent, in the API's sentence. Null when it was read. */
export function notReadableText(document: Pick<AgentDataAccess, 'readable' | 'detail'>): string | null {
  if (document.readable !== false) return null;
  const detail = text(document.detail);
  return detail ? maskAccountIds(detail) : DATA_ACCESS_NOT_READABLE_FALLBACK;
}

/** What the observed side rests on, with the reminder that it is an upper bound. */
export function basisText(observed: Pick<Observed, 'basis'> | null | undefined): string {
  return `Observed is taken from ${text(observed?.basis) || DEFAULT_BASIS}. ${UPPER_BOUND_NOTE}`;
}

/** What the comparison leaves out: the API's list, else the default one. Never empty. */
export function limitsList(sent: readonly (string | null | undefined)[] | null | undefined): readonly string[] {
  const list = shownNotes(Array.isArray(sent) ? sent : []);
  return list.length > 0 ? list : DEFAULT_LIMITS;
}

const CLASSIFICATION: Record<string, string> = { public: 'Public', internal: 'Internal', confidential: 'Confidential', restricted: 'Restricted' };

/** A data classification in words. Another value is shown as recorded; none is null. */
export function classificationLabel(value: string | null | undefined): string | null {
  const word = text(value);
  if (!word) return null;
  return own(CLASSIFICATION, word.toLowerCase()) ?? word;
}

export const NO_REGISTRATION_NOTE = 'This agent has no registration, so nothing is declared about its data. Only what its role can reach is shown.';

export interface DeclaredRow {
  label: string;
  value: string;
  /** True when the registration declares nothing here. */
  missing: boolean;
}

/** The declared side. An agent with no registration declares nothing, which is said once and not per field. */
export function declaredView(declared: AgentDataAccess['declared']): { note: string | null; rows: DeclaredRow[] } {
  if (declared?.registered === false) return { note: NO_REGISTRATION_NOTE, rows: [] };
  if (!declared) return { note: 'The API sent nothing about what is declared.', rows: [] };
  const classification = classificationLabel(declared.data_classification);
  const memory = text(declared.memory_id);
  return {
    note: null,
    rows: [
      { label: 'Data classification', value: classification ?? NONE_DECLARED, missing: classification === null },
      { label: 'Memory', value: memory || NONE_DECLARED, missing: memory === '' },
    ],
  };
}

/** Each kind as it reads inside a sentence, for one and for several. */
const KIND: Record<string, { one: string; many: string }> = {
  s3_bucket: { one: 'S3 bucket', many: 'S3 buckets' },
  knowledge_base: { one: 'knowledge base', many: 'knowledge bases' },
  memory: { one: 'AgentCore Memory', many: 'AgentCore Memory resources' },
  dynamodb_table: { one: 'DynamoDB table', many: 'DynamoDB tables' },
  secret: { one: 'secret', many: 'secrets' },
};

/** The order kinds are listed in; a kind this build does not know follows by name. */
const KIND_ORDER: readonly string[] = Object.keys(KIND);

function kindKey(kind: unknown): string {
  return text(kind).toLowerCase();
}

/** A kind inside a sentence. Null for a kind this build does not know. */
function knownKind(key: string, many: boolean): string | null {
  const words = own(KIND, key);
  return words ? (many ? words.many : words.one) : null;
}

/** The kind of a store as a label. A kind this build does not know is shown under its own word. */
export function kindLabel(kind: string | null | undefined, many = false): string {
  const key = kindKey(kind);
  const words = knownKind(key, many) ?? spelledOut(key);
  return words ? `${words.charAt(0).toUpperCase()}${words.slice(1)}` : 'Store of an unnamed kind';
}

const ACCESS: Record<string, string> = { read: 'Read', write: 'Write', read_write: 'Read and write', readwrite: 'Read and write' };

/** What the policies allow on a store. Not said is "Not said", never "None". */
export function accessLabel(access: string | null | undefined): string {
  const key = text(access).toLowerCase();
  if (!key) return 'Not said';
  return own(ACCESS, key) ?? spelledOut(key);
}

export interface KindCount {
  key: string;
  /** The count with its kind, as it reads inside a sentence: "2 knowledge bases". */
  text: string;
  count: number;
}

/**
 * How many stores of each kind the role's policies name. The API's own counts win; without
 * them they are counted from the stores it sent. Null when neither says anything, which is not
 * the same as none: a role that is not shown the stores and was sent no counts knows nothing.
 */
export function kindCounts(observed: Pick<Observed, 'counts' | 'stores'> | null | undefined, detailsShown: boolean): KindCount[] | null {
  const tally = new Map<string, number>();
  const sent = observed?.counts;
  const stores = observed?.stores;
  if (sent && typeof sent === 'object' && !Array.isArray(sent)) {
    for (const [kind, value] of Object.entries(sent)) {
      const n = wholeNumber(value);
      if (kindKey(kind) && n !== null) tally.set(kindKey(kind), n);
    }
  } else if (Array.isArray(stores) && (detailsShown || stores.length > 0)) {
    for (const store of stores) {
      const key = kindKey(store?.kind);
      if (key) tally.set(key, (tally.get(key) ?? 0) + 1);
    }
  } else {
    return null;
  }
  const rank = (key: string) => (KIND_ORDER.includes(key) ? KIND_ORDER.indexOf(key) : KIND_ORDER.length);
  return [...tally.entries()]
    .filter(([, count]) => count > 0)
    .sort((a, b) => rank(a[0]) - rank(b[0]) || a[0].localeCompare(b[0]))
    .map(([key, count]) => {
      const words = knownKind(key, count !== 1);
      // A kind this build does not know has no plural here, so it is named after the count.
      return { key, count, text: words ? `${count} ${words}` : `${count} of the kind “${spelledOut(key).toLowerCase()}”` };
    });
}

export const NO_STORE_NAMED = 'The role’s policies name no data store.';

/** The stores by kind, as one sentence. */
export function kindCountsText(counts: KindCount[] | null): string {
  if (counts === null) return NOT_KNOWN;
  if (counts.length === 0) return NO_STORE_NAMED;
  return counts.map((count) => count.text).join(', ');
}

/** Service words the API may use for a kind, beside the kinds themselves. */
const UNBOUNDED_KIND: Record<string, string> = {
  s3: 'S3 buckets',
  bedrock: 'knowledge bases',
  'bedrock-agentcore': 'AgentCore Memory resources',
};

/** The kind an entry of `unbounded` names: the entry itself when it is a word, else its `kind` or `service`. */
function unboundedKey(entry: unknown): string {
  if (typeof entry === 'string') return kindKey(entry);
  if (typeof entry !== 'object' || entry === null) return '';
  const named = entry as { kind?: unknown; service?: unknown };
  return kindKey(named.kind) || kindKey(named.service);
}

/** The kinds of store the policies do not bound, in words. An entry is a word, or an object that names a kind. */
export function unboundedKinds(entries: readonly unknown[] | null | undefined): string[] {
  const words = (Array.isArray(entries) ? entries : []).map((entry) => {
    const key = unboundedKey(entry);
    if (!key) return '';
    return own(UNBOUNDED_KIND, key) ?? knownKind(key, true) ?? spelledOut(key).toLowerCase();
  });
  return [...new Set(words.filter(Boolean))];
}

/**
 * Said when the policies allow reading every store of some kind. The list of stores is then
 * not the whole reach, which the sentence states. Null when nothing is unbounded.
 */
export function unboundedText(entries: readonly unknown[] | null | undefined): string | null {
  const kinds = unboundedKinds(entries);
  if (kinds.length === 0) return null;
  return `Not bounded by the role’s policies: ${kinds.join(', ')}. The policies allow every one of them, so the stores listed here are not the whole reach.`;
}

/** How many policies were read, with a note when the role carries more than were read. */
export function policiesReadText(observed: Pick<Observed, 'policies_read' | 'policies_truncated'> | null | undefined): string {
  const n = wholeNumber(observed?.policies_read);
  const read = n === null ? NOT_KNOWN : `${n} ${n === 1 ? 'policy' : 'policies'} read`;
  return observed?.policies_truncated === true ? `${read}. The role carries more policies than were read, so what is listed can be incomplete.` : read;
}

export const NOT_JUDGED_NOTE = 'Whether that policy is enough for the declared classification is not judged here.';
export const GUARDRAIL_NOT_KNOWN = 'Which guardrail applies to this agent could not be worked out from its role.';

/**
 * What was read about guardrails, as sentences. Only whether a sensitive-information policy is
 * present is stated, with its counts; it is never judged as enough. Empty when the API sent
 * nothing about guardrails.
 */
export function guardrailLines(guardrail: ObservedGuardrail | null | undefined): string[] {
  if (!guardrail || typeof guardrail !== 'object') return [];
  const state = text(guardrail.state).toLowerCase();
  const detail = text(guardrail.detail);
  if (state === 'none') return detail ? [maskAccountIds(detail)] : ['The role’s policies name no guardrail.'];
  if (state !== 'named') return [detail ? maskAccountIds(detail) : GUARDRAIL_NOT_KNOWN];

  const count = wholeNumber(guardrail.count);
  const lines = [count === null || count === 0 ? 'The role’s policies name one or more guardrails.' : `The role’s policies name ${count} ${count === 1 ? 'guardrail' : 'guardrails'}.`];
  const policy = guardrail.sensitive_information;
  if (policy === null) {
    lines.push(count === 1 ? 'It holds no sensitive-information policy.' : 'None of them holds a sensitive-information policy.');
  } else if (policy && typeof policy === 'object') {
    const types = wholeNumber(policy.pii_entity_types);
    const blocked = wholeNumber(policy.blocked);
    const anonymized = wholeNumber(policy.anonymized);
    const regexes = wholeNumber(policy.regexes);
    const parts: string[] = [];
    if (types !== null) {
      const actions = [blocked !== null ? `${blocked} blocked` : '', anonymized !== null ? `${anonymized} anonymized` : ''].filter(Boolean).join(', ');
      parts.push(`${types} ${types === 1 ? 'type' : 'types'} of personal data${actions ? ` (${actions})` : ''}`);
    }
    if (regexes !== null) parts.push(`${regexes} regular ${regexes === 1 ? 'expression' : 'expressions'}`);
    lines.push(parts.length > 0 ? `A sensitive-information policy is present: ${parts.join(' and ')}.` : 'A sensitive-information policy is present.');
    lines.push(NOT_JUDGED_NOTE);
  }
  if (detail) lines.push(maskAccountIds(detail));
  return lines;
}

export const CODE_ARTIFACT_NOTE = 'Holds the Runtime’s own code. It takes part in no finding.';
export const CONDITIONAL_NOTE = 'Granted under a condition, which was not evaluated.';
export const NO_TAG_READ = 'No classification tag read';
export const NOT_COMPARED = 'Not compared';

export interface StoreRow {
  key: string;
  kind: string;
  /** The store's ARN as sent, for the copy button. Null when it was not sent. */
  resource: string | null;
  access: string;
  classification: string;
  notes: string[];
}

/** The stores the policies name, as table rows. Listed only when the API says the caller's role is shown them. */
export function storeRows(observed: Pick<Observed, 'stores'> | null | undefined, detailsShown: boolean): StoreRow[] {
  if (!detailsShown) return [];
  return (Array.isArray(observed?.stores) ? observed.stores : [])
    .filter((store): store is DataStore => typeof store === 'object' && store !== null)
    .map((store, index) => {
      const codeArtifact = text(store.label).toLowerCase() === 'code_artifact';
      const label = text(store.label);
      const notes: string[] = [];
      if (codeArtifact) notes.push(CODE_ARTIFACT_NOTE);
      else if (label) notes.push(spelledOut(label));
      if (store.conditional === true) notes.push(CONDITIONAL_NOTE);
      if (store.declared === true) notes.push('Named by the registration.');
      if (store.declared === false) notes.push('Not named by the registration.');
      const resource = text(store.resource);
      return {
        key: `${resource}/${index}`,
        kind: kindLabel(store.kind),
        resource: resource || null,
        access: accessLabel(store.access),
        classification: classificationLabel(store.classification) ?? (codeArtifact ? NOT_COMPARED : NO_TAG_READ),
        notes,
      };
    });
}

export interface MemoryRow {
  key: string;
  /** The Memory's id, else its ARN, with any account id masked. Null when neither was sent. */
  name: string | null;
  facts: string[];
}

/** What was read of each Memory, as sentences. A setting the API did not send is left out, never assumed. */
export function memoryRows(observed: Pick<Observed, 'memory'> | null | undefined): MemoryRow[] {
  return (Array.isArray(observed?.memory) ? observed.memory : [])
    .filter((memory): memory is ObservedMemory => typeof memory === 'object' && memory !== null)
    .map((memory, index) => {
      const facts: string[] = [];
      if (memory.declared === true) facts.push('Named by the registration.');
      if (memory.declared === false) facts.push('Not named by the registration.');
      if (memory.granted === true) facts.push('Granted by the role’s policies.');
      if (memory.granted === false) facts.push('Not granted by the role’s policies.');
      if (memory.customer_managed_key === true) facts.push('Encrypted with a customer managed key.');
      if (memory.customer_managed_key === false) facts.push('Not encrypted with a customer managed key.');
      if (memory.customer_managed_key === null) facts.push('Its encryption was not read.');
      const expiry = wholeNumber(memory.event_expiry_days);
      if (expiry !== null) facts.push(`Events expire after ${expiry} ${expiry === 1 ? 'day' : 'days'}.`);
      const strategies = wholeNumber(memory.strategies);
      if (strategies !== null) facts.push(`${strategies} ${strategies === 1 ? 'strategy' : 'strategies'}.`);
      const classification = classificationLabel(memory.classification);
      if (classification) facts.push(`Classification tag: ${classification}.`);
      const name = text(memory.memory_id) || text(memory.resource);
      return { key: `${name}/${index}`, name: name ? maskAccountIds(name) : null, facts: facts.length > 0 ? facts : ['Nothing was read of its settings.'] };
    });
}

export interface FindingRow {
  key: string;
  severity: string;
  text: string;
  code: string;
}

/** The findings as rows: severity in words, the API's sentence (or the code spelled out), and the code. */
export function findingRows(findings: readonly DataFinding[] | null | undefined): FindingRow[] {
  return (Array.isArray(findings) ? findings : [])
    .filter((finding): finding is DataFinding => typeof finding === 'object' && finding !== null)
    .map((finding, index) => ({
      key: `${text(finding.code)}/${index}`,
      severity: severityLabel(finding.severity),
      text: maskAccountIds(reasonText(finding)),
      code: text(finding.code),
    }));
}

/** The heading of the list of what the comparison leaves out, which the sentences below point to. */
export const LIMITS_HEADING = 'Not covered by this comparison';

export const NO_FINDING_NOTE = 'No difference was found between what the registration declares and what the role’s policies allow.';
export const NOT_COMPARED_NOTE = 'Nothing was compared, because what the role can reach could not be read.';
export const NO_REGISTRATION_FINDING_NOTE = 'Nothing was compared, because this agent has no registration to compare with.';
export const PARTIAL_FINDING_NOTE = `No finding was raised from what was read, but not everything was read or compared. What was left out is listed under “${LIMITS_HEADING}”.`;
export const UNSTATED_FINDING_NOTE = `No finding was raised from what was read. The API did not say whether everything was compared: what the comparison leaves out is listed under “${LIMITS_HEADING}”.`;

/** The API's word for what an empty findings list means, narrowed. Null for a word this build does not know, a missing one included. */
export function comparisonOf(raw: string | null | undefined): DataComparison | null {
  const word = text(raw).toLowerCase();
  return word === 'complete' || word === 'partial' || word === 'not_registered' ? word : null;
}

/**
 * What an empty findings list means. Nothing compared, and not everything compared, are never
 * worded as nothing found: "No difference was found" is said only when the API says that the
 * comparison is complete, and nothing else in the answer says otherwise.
 *
 * An agent with no registration has nothing to be compared with, whichever of the two fields
 * says so. An API that sends no word (an older one) is taken to have left the question open.
 */
export function noFindingText(document: Pick<AgentDataAccess, 'readable' | 'declared' | 'comparison' | 'observed'>): string {
  if (document.readable === false) return NOT_COMPARED_NOTE;
  const comparison = comparisonOf(document.comparison);
  if (comparison === 'not_registered' || document.declared?.registered === false) return NO_REGISTRATION_FINDING_NOTE;
  if (comparison === 'partial') return PARTIAL_FINDING_NOTE;
  // An answer that says "complete" beside policies that were not all read contradicts itself.
  if (comparison === 'complete') return document.observed?.policies_truncated === true ? PARTIAL_FINDING_NOTE : NO_FINDING_NOTE;
  return UNSTATED_FINDING_NOTE;
}
