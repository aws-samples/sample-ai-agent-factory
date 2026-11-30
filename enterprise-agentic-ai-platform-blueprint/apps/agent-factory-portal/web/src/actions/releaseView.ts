// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import type { EvalRuns, PendingApproval, ReleaseApproval, ReleaseDecisionEvent, ReleaseEvidence } from '../api/client';
import { maskAccountIds } from '../components/shared/arnDisplay';
import { asSentence } from '../components/shared/sentence';
import { reasonError, rolesPhrase, shortSha256 } from './decisionRules';
import { statusView as registrationStatusView } from './registrationView';
import type { ReleaseDecisionInput, ReleaseDecisionResult } from './releaseClient';

/**
 * Pure view rules for release approval: what waits, the evidence beside the decision, who is
 * offered the decision, and what is said before and after it. The release approval function of
 * the API enforces every rule itself, on the pipeline as it reads it again; these decide what
 * is offered, from what the read API says the caller may do.
 */

interface ReleaseFeatures {
  governedActions?: unknown;
  releaseApproval?: unknown;
}

/** True when the deployment takes release decisions: both switches are the boolean `true`. */
export function releaseEnabled(features: ReleaseFeatures | null | undefined): boolean {
  return features?.governedActions === true && features?.releaseApproval === true;
}

// --- Whether an approval waits ------------------------------------------------------------------

export type ReleaseState = 'waiting' | 'none' | 'not_readable' | 'not_decidable' | 'not_active' | 'no_pipeline' | 'unknown';

const STATES: ReadonlySet<string> = new Set(['waiting', 'none', 'not_readable', 'not_decidable', 'not_active', 'no_pipeline']);

/** The approval that waits, or null: nothing waits, or the answer does not name the execution. */
export function pendingApproval(runs: Pick<EvalRuns, 'pending_approval'> | null | undefined): PendingApproval | null {
  const pending = runs?.pending_approval;
  if (typeof pending !== 'object' || pending === null) return null;
  return typeof pending.execution_id === 'string' && pending.execution_id.trim() !== '' ? pending : null;
}

/**
 * The state of the release approval, as the API says it. `waiting` is read only together with
 * the approval that waits: a state that says so without naming one is not known. An answer
 * that carries an approval and no state word (an API that sends only the approval) is waiting.
 */
export function releaseState(runs: Pick<EvalRuns, 'pending_approval' | 'release_approval'> | null | undefined): ReleaseState {
  const word = (runs?.release_approval?.state ?? '').trim().toLowerCase();
  const pending = pendingApproval(runs);
  if (word === '') return pending ? 'waiting' : 'not_active';
  if (!STATES.has(word)) return 'unknown';
  if (word === 'waiting') return pending ? 'waiting' : 'unknown';
  return word as ReleaseState;
}

export interface StateNote {
  heading: string;
  body: string;
}

const FALLBACK_NOTE: Record<'none' | 'not_readable' | 'not_decidable' | 'unknown', StateNote> = {
  none: { heading: 'No approval waits', body: 'No production approval of this agent’s pipeline waits for a decision.' },
  not_readable: {
    heading: 'Not readable',
    body: 'Whether a production approval of this agent’s pipeline waits could not be read.',
  },
  not_decidable: {
    heading: 'An approval is in progress and cannot be decided here',
    body: 'A production approval of this agent’s pipeline is in progress, and it cannot be decided through the portal. Decide it in the AWS CodePipeline console.',
  },
  unknown: {
    heading: 'State of the approval not known',
    body: 'The API gave a state of the release approval this portal does not know, so it does not say whether an approval waits, and offers no decision.',
  },
};

/** Said when the API says that an approval waits and names none: there is nothing to show or to decide. */
export const WAITING_UNNAMED_NOTE: StateNote = {
  heading: 'An approval waits and was not named',
  body: 'The API says that a production approval waits and did not say which, so it cannot be shown or decided here. Read the evidence again.',
};

/**
 * What the panel says in a state other than `waiting`. The API's own sentence is shown where
 * it sent one. Null for `waiting`, and for the two states in which release approval is not at
 * work for this agent (`not_active`, `no_pipeline`): nothing is said for them.
 */
export function stateNote(runs: Pick<EvalRuns, 'pending_approval' | 'release_approval'> | null | undefined): StateNote | null {
  const state = releaseState(runs);
  if (state === 'waiting' || state === 'not_active' || state === 'no_pipeline') return null;
  if (state === 'unknown' && (runs?.release_approval?.state ?? '').trim().toLowerCase() === 'waiting') return WAITING_UNNAMED_NOTE;
  const note = FALLBACK_NOTE[state];
  const detail = asSentence(runs?.release_approval?.detail ?? '');
  const code = (runs?.release_approval?.error_code ?? '').trim();
  if (state === 'none') return note;
  if (state === 'not_decidable') return detail ? { heading: note.heading, body: detail } : note;
  // Not readable, or not known: the page's sentence first, then the API's, then the error code.
  const why = detail || (code ? `${code}.` : '');
  return { heading: note.heading, body: why ? `${note.body} ${why}` : note.body };
}

/** The approval as the pipeline names it: "ProdApproval in stage Prod". */
export function approvalName(pending: Pick<PendingApproval, 'stage' | 'action'>): string {
  const action = (pending.action ?? '').trim() || 'A manual approval';
  const stage = (pending.stage ?? '').trim();
  return stage ? `${action} in stage ${stage}` : action;
}

// --- What a decision does, said before it is taken ----------------------------------------------

export const DECISION_EFFECTS: readonly string[] = [
  'Approving lets the execution go on with what follows the approval in the production stage. The pipeline deploys; the portal only hands over the decision.',
  'Rejecting fails the execution at this approval, and nothing of it is deployed to production. A later execution asks for approval again.',
  'An approval that nobody answers fails in the same way when the pipeline’s time limit for it runs out: seven days, unless the pipeline sets another.',
];

/** Whose name the pipeline keeps, and where the person's is. */
export const RECORD_NOTE =
  'The decision is handed to AWS CodePipeline by the portal’s release approval function. The pipeline’s own record therefore names that function’s role, with a summary that holds the portal’s reference, your role and your reason, and not your name. Who decided is kept in the portal’s audit trail under the same reference.';

/** The roles that decide a release. It must be the API's own list (`RELEASE_APPROVER_ROLES`). */
export const RELEASE_DECIDE_ROLES: readonly string[] = ['approver', 'platform', 'security'];

export const WHO_DECIDES_RELEASE = `A release is decided by ${rolesPhrase(RELEASE_DECIDE_ROLES)}, by a person who holds the tenant of every cell that uses the pipeline.`;

/** The two-person rule, said beside every decision. Whether it stops the caller is the API's to say (`approve_refusal`). */
export const TWO_PERSON_NOTE =
  'Two people: whoever proposed a change that was approved for this Workstream in the last 30 days cannot approve the release, because it may carry that change. Another person approves it. Rejecting is open to everyone who may decide.';

export const NOT_ENABLED_NOTE =
  'No decision is offered here: the configuration of this portal does not switch release approval on. The approval can be answered in AWS CodePipeline.';
export const NO_AUTHORITY_NOTE = `Deciding a release needs the release approval authority, which you do not hold. ${WHO_DECIDES_RELEASE}`;
export const NO_EVIDENCE_NOTE =
  'The API sent no evidence reference for this approval, so no decision can be taken here: a decision names the evidence it was taken on.';
export const NO_CELL_NOTE =
  'The API did not name the cell whose pipeline holds this approval, so no decision can be sent from here.';
export const JUST_DECIDED_NOTE =
  'A decision on this execution was sent from this page a moment ago, and the pipeline still lists its approval as waiting. Read the evidence again in a moment.';

export const ATTEST_LABEL = 'I have reviewed the evidence above and state so, in place of an evaluation gate.';
export const ATTEST_HINT =
  'This pipeline has no evaluation gate, so the API accepts an approval only with this statement. It is recorded with the decision. A rejection needs none.';
export const ATTEST_MISSING = 'Tick the statement above to approve: this pipeline has no evaluation gate.';

// --- Who is offered what ------------------------------------------------------------------------

export interface OfferedRelease {
  /** The reason field is shown, with whichever of the two decisions is open. */
  decide: boolean;
  approve: boolean;
  reject: boolean;
  /** True when an approval needs the evidence attested: the pipeline has no evaluation gate. */
  attest: boolean;
  /** Why no decision is offered at all. */
  note: string | null;
  /** Why Approve is not open while Reject is, in the API's words. */
  approveNote: string | null;
}

const NOT_OFFERED: OfferedRelease = { decide: false, approve: false, reject: false, attest: false, note: null, approveNote: null };

function refusal(lead: string, raw: string | null | undefined): string | null {
  const said = asSentence(raw ?? '');
  return said ? `${lead} ${said}` : null;
}

/**
 * What the panel offers. The API says what the release approval function would decide for this
 * caller on what it read (`can_approve`, `can_reject`, and why not): that word decides, and
 * the profile's own (`can_approve_release`) stands in only when the answer carries neither
 * boolean. This only decides what is shown: the function decides again, on the pipeline as it
 * is when the request arrives, and its refusal is displayed.
 */
export function offeredRelease(input: {
  features: ReleaseFeatures | null | undefined;
  user: { can_approve_release?: unknown } | null | undefined;
  runs: Pick<EvalRuns, 'pending_approval' | 'release_evidence' | 'release_approval'> | null | undefined;
  /** The execution a decision was sent for from this page, when one was. */
  decidedExecution?: string | null;
}): OfferedRelease {
  const { features, user, runs } = input;
  const pending = pendingApproval(runs);
  if (releaseState(runs) !== 'waiting' || !pending) return NOT_OFFERED;
  if (input.decidedExecution && input.decidedExecution === pending.execution_id) return { ...NOT_OFFERED, note: JUST_DECIDED_NOTE };
  if (!releaseEnabled(features)) return { ...NOT_OFFERED, note: NOT_ENABLED_NOTE };
  const approval: Partial<ReleaseApproval> = runs?.release_approval ?? {};
  const said = typeof approval.can_approve === 'boolean' || typeof approval.can_reject === 'boolean';
  // Only the boolean `true` opens a decision.
  const approve = said ? approval.can_approve === true : user?.can_approve_release === true;
  const reject = said ? approval.can_reject === true : user?.can_approve_release === true;
  if (!approve && !reject) {
    return { ...NOT_OFFERED, note: refusal('No decision on this release is open to you:', approval.reject_refusal ?? approval.approve_refusal) ?? NO_AUTHORITY_NOTE };
  }
  if (!releaseAddress(pending)) return { ...NOT_OFFERED, note: NO_CELL_NOTE };
  if (shortSha256(runs?.release_evidence?.evidence_sha256) === null) return { ...NOT_OFFERED, note: NO_EVIDENCE_NOTE };
  return {
    decide: true,
    approve,
    reject,
    attest: approve && approval.attestation_required === true,
    note: null,
    approveNote: approve ? null : (refusal('Approving is not open to you:', approval.approve_refusal) ?? 'Approving is not open to you. Rejecting is.'),
  };
}

/** The cell a decision is addressed to, or null when the approval does not name one completely. */
export function releaseAddress(pending: Pick<PendingApproval, 'cell'> | null | undefined): { agentId: string; tenantId: string; environment: string } | null {
  const cell = pending?.cell;
  const text = (value: unknown) => (typeof value === 'string' ? value.trim() : '');
  const agentId = text(cell?.agent_id);
  const tenantId = text(cell?.tenant_id);
  const environment = text(cell?.environment);
  return agentId && tenantId && environment ? { agentId, tenantId, environment } : null;
}

export interface ReleaseRequest {
  /** The Workstream's agent id of the cell: the id in the path of the request. */
  agentId: string;
  body: ReleaseDecisionInput;
}

/**
 * The request of a decision, or null when something it must name is missing: the cell, the
 * execution, the evidence, or a reason the API would accept. The attestation is sent only when
 * it was given, and only with an approval.
 */
export function releaseRequest(
  decision: 'approve' | 'reject',
  runs: Pick<EvalRuns, 'pending_approval' | 'release_evidence'> | null | undefined,
  reason: string,
  attested: boolean,
): ReleaseRequest | null {
  const pending = pendingApproval(runs);
  const address = releaseAddress(pending);
  const raw = runs?.release_evidence?.evidence_sha256;
  const hash = typeof raw === 'string' ? raw.trim() : '';
  if (!pending || !address || shortSha256(hash) === null || reasonError(reason) !== null) return null;
  return {
    agentId: address.agentId,
    body: {
      tenant_id: address.tenantId,
      environment: address.environment,
      execution_id: pending.execution_id,
      reason: reason.trim(),
      evidence_sha256: hash,
      ...(decision === 'approve' && attested ? { evidence_attested: true } : {}),
    },
  };
}

// --- The evidence beside the decision -----------------------------------------------------------

export interface EvidenceRow {
  key: string;
  label: string;
  /** One line per fact. A fact that is not known says so, in words. */
  lines: string[];
  /** True for a fact that speaks against an approval, or that could not be read. */
  attention?: boolean;
}

export const NOT_KNOWN = 'Not known';

/** The facts the rows below word. Any other fact of the evidence is shown under its own name. */
const WORDED: ReadonlySet<string> = new Set([
  'agent_id',
  'agent_name',
  'cell',
  'pipeline_name',
  'execution_id',
  'stage',
  'action',
  'waiting_since',
  'source_revision',
  'source_summary',
  'evaluation_gate',
  'registration',
  'risk_level',
  'risk_reasons',
  'contained',
  'approved_proposals',
  'proposals_read',
  'proposals_window_days',
  'not_included',
  'evidence_sha256',
]);

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

const text = (value: unknown): string => (typeof value === 'string' ? value.trim() : '');
const masked = (value: unknown): string => maskAccountIds(text(value));

/** A field name as words: `evaluation_gate_status` reads "Evaluation gate status". */
export function factLabel(key: string): string {
  const words = key
    .replace(/([a-z0-9])([A-Z])/g, '$1 $2')
    .replace(/[_-]+/g, ' ')
    .trim()
    .toLowerCase();
  return words ? words[0].toUpperCase() + words.slice(1) : 'Fact';
}

const MAX_DEPTH = 3;

/** A value of a fact this page has no wording for, on one line. A missing value is "Not known", never a guess. */
function inline(value: unknown, depth: number): string {
  if (value === null || value === undefined) return NOT_KNOWN;
  if (typeof value === 'string') return value.trim() === '' ? NOT_KNOWN : masked(value);
  if (typeof value === 'boolean') return value ? 'Yes' : 'No';
  if (typeof value === 'number') return Number.isFinite(value) ? String(value) : NOT_KNOWN;
  if (depth >= MAX_DEPTH) return maskAccountIds(JSON.stringify(value));
  if (Array.isArray(value)) return value.length === 0 ? 'None' : value.map((item) => inline(item, depth + 1)).join(', ');
  if (isRecord(value)) {
    const entries = Object.entries(value);
    return entries.length === 0 ? NOT_KNOWN : entries.map(([key, item]) => `${factLabel(key).toLowerCase()} ${inline(item, depth + 1)}`).join('; ');
  }
  return NOT_KNOWN;
}

function gateRow(evidence: ReleaseEvidence): EvidenceRow {
  const gate = evidence.evaluation_gate;
  const row = (lines: string[], attention = false): EvidenceRow => ({ key: 'evaluation_gate', label: 'Evaluation gate', lines, attention });
  if (!isRecord(gate)) return row([NOT_KNOWN], true);
  if (gate.in_pipeline === false) return row(['This pipeline has no evaluation gate. An approval then needs a statement that the evidence was reviewed.'], true);
  if (gate.read === false) return row(['The runs of the gate in this execution could not be read, so its result is not known.'], true);
  const status = text(gate.status);
  if (status === '') return row(['It did not run in this execution.'], true);
  const summary = masked(gate.summary);
  return row([status, ...(summary ? [summary] : [])], status !== 'Succeeded');
}

function registrationRow(evidence: ReleaseEvidence): EvidenceRow {
  const registration = evidence.registration;
  const row = (lines: string[], attention = false): EvidenceRow => ({ key: 'registration', label: 'Registration', lines, attention });
  if (!isRecord(registration)) return row([NOT_KNOWN], true);
  if (registration.registered === false) return row(['This agent has no registration.'], true);
  const status = text(registration.status);
  const reviewBy = text(registration.review_by);
  const reviewed = text(registration.last_reviewed_at);
  return row(
    [
      status ? registrationStatusView(status).label : NOT_KNOWN,
      reviewBy ? `Review due by ${reviewBy}` : 'No review date',
      reviewed ? `Last reviewed ${reviewed.slice(0, 10)}` : 'Not reviewed yet',
    ],
    status !== 'APPROVED',
  );
}

function proposalsRow(evidence: ReleaseEvidence): EvidenceRow {
  const days = typeof evidence.proposals_window_days === 'number' && Number.isFinite(evidence.proposals_window_days) ? evidence.proposals_window_days : null;
  const label = days === null ? 'Changes approved for this Workstream' : `Changes approved for this Workstream in the last ${days} days`;
  const row = (lines: string[], attention = false): EvidenceRow => ({ key: 'approved_proposals', label, lines, attention });
  // A list that could not be read is never an empty one.
  if (evidence.proposals_read === false) return row(['Could not be read, so it is not known whether a change was approved.'], true);
  const proposals = Array.isArray(evidence.approved_proposals) ? evidence.approved_proposals.filter(isRecord) : [];
  if (proposals.length === 0) return row(['None']);
  return row(
    proposals.map((proposal) => {
      const id = text(proposal.proposal_id);
      const at = text(proposal.approved_at);
      return `${id ? `Proposal ${id}` : 'A proposal'}${at ? `, approved ${at.slice(0, 10)}` : ''}`;
    }),
  );
}

/**
 * The evidence as rows, in a fixed order. What is not known is said in words, a list that
 * could not be read is never shown as empty, and a fact this page has no wording for is shown
 * under its own name, so that nothing the API sent is left out.
 */
export function evidenceRows(evidence: ReleaseEvidence | null | undefined): EvidenceRow[] {
  if (!isRecord(evidence)) return [];
  const rows: EvidenceRow[] = [];
  const cell = isRecord(evidence.cell) ? evidence.cell : null;
  const agent = text(evidence.agent_name) || text(evidence.agent_id);
  if (agent || cell) {
    rows.push({
      key: 'agent',
      label: 'Agent',
      lines: [
        agent || NOT_KNOWN,
        ...(cell ? [`Workstream cell ${text(cell.tenant_id) || NOT_KNOWN}/${text(cell.agent_id) || NOT_KNOWN}${text(cell.environment) ? ` (${text(cell.environment)})` : ''}`] : []),
      ],
    });
  }
  const revision = masked(evidence.source_revision);
  const summary = masked(evidence.source_summary);
  rows.push({
    key: 'source',
    label: 'Source revision',
    lines: revision ? [revision, ...(summary ? [summary] : [])] : ['Not known: the execution is not among the newest executions the portal lists.'],
    attention: !revision,
  });
  rows.push(gateRow(evidence));
  rows.push(registrationRow(evidence));
  const level = text(evidence.risk_level);
  const reasons = Array.isArray(evidence.risk_reasons) ? evidence.risk_reasons.filter((code): code is string => typeof code === 'string' && code.trim() !== '') : [];
  rows.push({
    key: 'risk',
    label: 'Risk level',
    lines: [level ? level[0].toUpperCase() + level.slice(1) : NOT_KNOWN, ...(reasons.length > 0 ? [`Reasons: ${reasons.join(', ')}`] : [])],
    attention: level === 'high' || level === 'critical' || level === '',
  });
  rows.push({
    key: 'contained',
    label: 'Containment',
    lines: [evidence.contained === true ? 'Contained: invocations of the agent are denied.' : evidence.contained === false ? 'Not contained' : NOT_KNOWN],
    attention: evidence.contained !== false,
  });
  rows.push(proposalsRow(evidence));
  const left = Array.isArray(evidence.not_included) ? evidence.not_included.filter((line): line is string => typeof line === 'string' && line.trim() !== '') : [];
  if (left.length > 0) rows.push({ key: 'not_included', label: 'Not in this evidence', lines: left.map((line) => masked(line)) });
  for (const [key, value] of Object.entries(evidence)) {
    if (!WORDED.has(key)) rows.push({ key: `fact:${key}`, label: factLabel(key), lines: [inline(value, 0)] });
  }
  return rows;
}

/** Said in place of the rows when the API sent no evidence with a waiting approval. */
export const NO_EVIDENCE_ROWS = 'The API sent no evidence for this approval.';

// --- What a decision made true ------------------------------------------------------------------

export interface ReleaseMessage {
  text: string;
  /** `done`: the pipeline took the answer. `unsure`: the API did not say so. */
  tone: 'done' | 'unsure';
}

/**
 * What to say after a decision the API answered with success. The function answers so only
 * for a decision the pipeline accepted, and says `outcome: "allowed"`; an answer without that
 * word is read the same way. Any other word is shown as recorded and nothing is claimed.
 */
export function releaseMessage(decision: 'approve' | 'reject', result: Pick<ReleaseDecisionResult, 'outcome'> | null | undefined): ReleaseMessage {
  const outcome = (result?.outcome ?? '').trim().toLowerCase();
  if (outcome === '' || outcome === 'allowed') {
    return {
      tone: 'done',
      text:
        decision === 'approve'
          ? 'The approval was handed to the pipeline. The execution goes on with what follows the approval in the production stage.'
          : 'The rejection was handed to the pipeline. The execution fails at the approval, and nothing of it is deployed to production.',
    };
  }
  return {
    tone: 'unsure',
    text: `The decision was sent, and the API answered with the outcome “${outcome}”. Read the evidence again to see whether the approval still waits.`,
  };
}

// --- The decisions taken so far -----------------------------------------------------------------

const DECISION_LABEL: Record<string, string> = { release_approve: 'Approve release', release_reject: 'Reject release' };

export function releaseActionLabel(action: string): string {
  return Object.prototype.hasOwnProperty.call(DECISION_LABEL, action) ? DECISION_LABEL[action] : action;
}

export interface ReleaseHistoryRow {
  key: string;
  at: string;
  actor: string;
  role: string;
  action: string;
  /** `allowed`, `denied`, `failed`, or `incomplete` for an intent with no result. */
  outcome: string;
  /** What the pipeline was told, in words. Empty when the event does not say. */
  told: string;
  execution: string;
  reason: string;
}

/** Said under the history: what it lists, and what it cannot list. */
export const HISTORY_SCOPE_NOTE =
  'Only decisions taken through the portal are listed. An approval that was answered in the AWS CodePipeline console is not in this history.';

/** Said of a decision of which it is not known whether the pipeline received it. */
export const NOT_CONFIRMED = 'Not known whether the pipeline received it';

/**
 * One row per decision. A decision the function allowed is written as an intent and a result
 * that share a request id: the result is the row. An intent whose result never arrived is kept
 * and marked, because the pipeline may have been told. A refusal is a row of its own.
 */
export function releaseHistoryRows(events: readonly ReleaseDecisionEvent[] | null | undefined): ReleaseHistoryRow[] {
  const list = (events ?? []).filter((e) => typeof e === 'object' && e !== null);
  const answered = (e: ReleaseDecisionEvent) => `${e.request_id}\u0000${e.action}`;
  const withResult = new Set(list.filter((e) => e.phase === 'result').map(answered));
  return list
    .filter((e) => e.phase === 'result' || !withResult.has(answered(e)))
    .map((e) => {
      const after = (e.status_after ?? '').trim();
      return {
        key: e.event_id,
        at: e.at,
        actor: e.actor_label ?? '',
        role: e.actor_role ?? '',
        action: e.action,
        outcome: e.phase === 'result' ? e.outcome : 'incomplete',
        told: after.toLowerCase() === 'unknown' ? NOT_CONFIRMED : after,
        execution: (e.execution_id ?? '').trim(),
        reason: e.reason ?? '',
      };
    });
}
