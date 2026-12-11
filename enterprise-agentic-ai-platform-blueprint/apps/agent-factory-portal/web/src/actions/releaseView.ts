// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import type { EvalRuns, PendingApproval, ReleaseApproval, ReleaseDecisionEvent, ReleaseEvidence } from '../api/client';
import { maskAccountIds } from '../components/shared/arnDisplay';
import { asSentence } from '../components/shared/sentence';
import { reasonError, refusalRule, rolesPhrase, shortSha256 } from './decisionRules';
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

export type ReleaseState = 'waiting' | 'none' | 'not_readable' | 'not_decidable' | 'paused_elsewhere' | 'not_active' | 'no_pipeline' | 'unknown';

const STATES: ReadonlySet<string> = new Set(['waiting', 'none', 'not_readable', 'not_decidable', 'paused_elsewhere', 'not_active', 'no_pipeline']);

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

/** A manual approval the pipeline is paused at and the portal does not decide, as the page lists it. */
export interface PausedStep {
  /** The step as the pipeline names it: "GatewayPermissionReady in stage RegistryRoles". An account id inside a name is masked. */
  name: string;
  /** The execution the stage holds. Empty where the API names none. */
  execution: string;
  /** Since when the step waits, where the API says a time (`waitingSince`). Null where it does not: no time is then said. */
  since: string | null;
}

export interface StateNote {
  heading: string;
  body: string;
  /** With a pause at a step the portal does not decide: the steps, listed under the body in the pipeline's order. */
  steps?: PausedStep[];
  /** How many more such steps wait than `steps` lists. */
  more?: number;
  /** Said under the list of steps. */
  after?: string;
}

const FALLBACK_NOTE: Record<'none' | 'not_readable' | 'not_decidable' | 'paused_elsewhere' | 'unknown', StateNote> = {
  none: { heading: 'No approval waits', body: 'No production approval of this agent’s pipeline waits for a decision.' },
  not_readable: {
    heading: 'Not readable',
    body: 'Whether a production approval of this agent’s pipeline waits could not be read.',
  },
  not_decidable: {
    heading: 'An approval is in progress and cannot be decided here',
    body: 'A production approval of this agent’s pipeline is in progress, and it cannot be decided through the portal. Decide it in the AWS CodePipeline console.',
  },
  paused_elsewhere: {
    heading: 'The pipeline is paused at a step the portal does not decide',
    body: 'This agent’s pipeline is paused at a manual approval that is not its production approval. That step is answered in the pipeline, in AWS CodePipeline, and not in the portal. No production approval waits, so there is nothing to decide here.',
  },
  unknown: {
    heading: 'State of the approval not known',
    body: 'The API gave a state of the release approval this portal does not know, so it does not say whether an approval waits, and offers no decision.',
  },
};

/** The most steps of a pause the page lists. The API lists at most as many, and counts the rest itself. */
export const PAUSED_STEPS_SHOWN = 20;

/** Said above the steps of a pause, and under them: where the step is answered, and that nothing is decided here. */
export const PAUSED_AT_ONE = 'This agent’s pipeline waits at a manual approval that is not its production approval:';
export const PAUSED_AT_SEVERAL = 'This agent’s pipeline waits at manual approvals that are not its production approval:';
export const PAUSED_ANSWERED_ONE =
  'This step is answered in the pipeline, in AWS CodePipeline, and not in the portal. No production approval waits, so there is nothing to decide here.';
export const PAUSED_ANSWERED_SEVERAL =
  'These steps are answered in the pipeline, in AWS CodePipeline, and not in the portal. No production approval waits, so there is nothing to decide here.';
export const PAUSED_SEVERAL_HEADING = 'The pipeline is paused at steps the portal does not decide';

/** The last line of the list when more steps wait than are listed. */
export function pausedMoreLine(more: number): string {
  return more === 1 ? 'One more manual approval, which is not listed here.' : `${more} more manual approvals, which are not listed here.`;
}

/** Every step of a pause the API lists that names a stage or an action, in the API's order. */
function listedSteps(runs: Pick<EvalRuns, 'release_approval'> | null | undefined): PausedStep[] {
  const raw = runs?.release_approval?.paused_at;
  if (!Array.isArray(raw)) return [];
  const word = (value: unknown): string => (typeof value === 'string' ? value.trim() : '');
  const steps: PausedStep[] = [];
  for (const entry of raw) {
    if (typeof entry !== 'object' || entry === null) continue;
    const stage = word(entry.stage);
    const action = word(entry.action);
    // An entry that names neither says nothing of where the pipeline waits.
    if (stage === '' && action === '') continue;
    steps.push({
      name: maskAccountIds(approvalName({ stage, action })),
      execution: word(entry.execution_id),
      since: waitingSince({ waiting_since: entry.since }),
    });
  }
  return steps;
}

/**
 * The manual approvals the pipeline is paused at, as the API lists them (`paused_at`), in the
 * API's order: each with its stage and action as the pipeline names them. An entry that names
 * neither is left out: there is nothing to say of it. Nothing here is ever sent back. The page
 * shows the steps and offers no way to answer one.
 */
export function pausedSteps(runs: Pick<EvalRuns, 'release_approval'> | null | undefined): PausedStep[] {
  return listedSteps(runs).slice(0, PAUSED_STEPS_SHOWN);
}

/** How many more steps wait than `pausedSteps` lists: what the API counted beyond its list, and what the page cut. */
export function pausedMore(runs: Pick<EvalRuns, 'release_approval'> | null | undefined): number {
  const said = runs?.release_approval?.paused_more;
  const counted = typeof said === 'number' && Number.isInteger(said) && said > 0 ? said : 0;
  return counted + Math.max(listedSteps(runs).length - PAUSED_STEPS_SHOWN, 0);
}

/** Said when the API says that an approval waits and names none: there is nothing to show or to decide. */
export const WAITING_UNNAMED_NOTE: StateNote = {
  heading: 'An approval waits and was not named',
  body: 'The API says that a production approval waits and did not say which, so it cannot be shown or decided here. Read the evidence again.',
};

/**
 * What the panel says in a state other than `waiting`. The API's own sentence is shown where
 * it sent one. Null for `waiting`, and for the two states in which release approval is not at
 * work for this agent (`not_active`, `no_pipeline`): nothing is said for them.
 *
 * A pause at a step the portal does not decide is said with the steps the API lists, each by
 * its stage and action. Where the API lists none, its sentence stands, and without one the
 * page's own. The note offers nothing: such a step is answered in the pipeline.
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
  if (state === 'paused_elsewhere') {
    const steps = pausedSteps(runs);
    const more = pausedMore(runs);
    if (steps.length === 0) return detail ? { heading: note.heading, body: detail } : note;
    const several = steps.length + more > 1;
    return {
      heading: several ? PAUSED_SEVERAL_HEADING : note.heading,
      body: several ? PAUSED_AT_SEVERAL : PAUSED_AT_ONE,
      steps,
      more,
      after: several ? PAUSED_ANSWERED_SEVERAL : PAUSED_ANSWERED_ONE,
    };
  }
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

/**
 * Said where the time would stand when the API does not say since when an approval waits.
 * Why it does not is the API's to say, in a note of its own that the view shows under the
 * panel: the action executions of the execution could not be read, or do not hold the approval.
 */
export const WAITING_SINCE_NOT_KNOWN = 'When it began to wait is not known.';

/**
 * Since when the approval waits, as the API says it (`waiting_since`: the start of the
 * approval's own action execution), or null where it does not say: the field is null or
 * absent, or holds something that is no time. Null is then said in words
 * (`WAITING_SINCE_NOT_KNOWN`) and never left as an empty place, and what is no time is never
 * drawn as one.
 */
export function waitingSince(pending: Pick<PendingApproval, 'waiting_since'> | null | undefined): string | null {
  const said = typeof pending?.waiting_since === 'string' ? pending.waiting_since.trim() : '';
  return said !== '' && Number.isFinite(Date.parse(said)) ? said : null;
}

// --- What a decision does, said before it is taken ----------------------------------------------

const APPROVING =
  'Approving lets the execution go on with what follows the approval in the production stage. The pipeline deploys; the portal only hands over the decision.';
const UNANSWERED =
  'An approval that nobody answers fails in the same way when the pipeline’s time limit for it runs out: seven days, unless the pipeline sets another.';

/**
 * What a rejection does, as far as it holds for every pipeline: the execution fails at the
 * approval and what follows the approval does not run. It does not say that production is
 * untouched: a rejection takes nothing back, and a pipeline can have deployed to the
 * production account in a stage before this approval. The Workload pipeline of a Workstream
 * with a Tool Gateway does (its roles stage runs before `ProdGatewayApproval`).
 */
export const REJECTION_HOLDS = 'nothing that follows the approval in the production stage runs. What the pipeline deployed before the approval stays as it is.';

/**
 * What each decision does, said before one is taken. The three sentences hold for every
 * pipeline, whatever its approval action is called, and claim nothing about what a pipeline
 * did before the approval: what it did is said beside them only where the API says it
 * (`beforeApproval`). The name of the approval action is not read for it: a name is not a
 * fact about a pipeline.
 */
export const DECISION_EFFECTS: readonly string[] = [
  APPROVING,
  `Rejecting fails the execution at this approval, and ${REJECTION_HOLDS} A later execution asks for approval again.`,
  UNANSWERED,
];

/** Said above what the API lists as deployed before the approval. */
export const DEPLOYED_BEFORE_LEAD = 'Before this approval, this execution has already done the following, which a rejection does not take back:';
/**
 * Said when the API sends an empty list: no deployment action of the execution succeeded in
 * the account of the Workstream's production cell before the approval. It is the API's word,
 * and is worded as such; the API reads the pipeline's deployment actions, not what a build
 * action did.
 */
export const NOTHING_DEPLOYED_BEFORE =
  'The API reports no deployment action of this execution that succeeded in the account of the Workstream’s production cell before this approval. That says nothing of what a build action of the pipeline did.';

export interface BeforeApproval {
  lead: string;
  /** The API's sentences, each closed with a full stop and with any account id masked. Empty when it says that nothing was deployed. */
  sentences: string[];
}

/**
 * What the execution that waits deployed before the approval, as the API says it
 * (`pending_approval.deployed_before`): one sentence for each deployment action that
 * succeeded where the Workstream's production cell is, and a rejection takes none of it back.
 * Null when the API does not say (the field is absent, null, or not a list of sentences): the
 * page then says nothing of it, and never that nothing was deployed.
 */
export function beforeApproval(pending: PendingApproval | null | undefined): BeforeApproval | null {
  const raw = pending?.deployed_before;
  if (!Array.isArray(raw)) return null;
  const sentences = raw.filter((line): line is string => typeof line === 'string' && line.trim() !== '').map((line) => asSentence(maskAccountIds(line)));
  // A list with entries that are no sentences says nothing, which is not the same as an empty list.
  if (sentences.length !== raw.length) return null;
  return sentences.length === 0 ? { lead: NOTHING_DEPLOYED_BEFORE, sentences: [] } : { lead: DEPLOYED_BEFORE_LEAD, sentences };
}

/** Whose name the pipeline keeps, and where the person's is. */
export const RECORD_NOTE =
  'The decision is handed to AWS CodePipeline by the portal’s release approval function. The pipeline’s own record therefore names that function’s role, with a summary that holds the portal’s reference, your role and your reason, and not your name. Who decided is kept in the portal’s audit trail under the same reference.';

/** The roles that decide a release. It must be the API's own list (`RELEASE_APPROVER_ROLES`). */
export const RELEASE_DECIDE_ROLES: readonly string[] = ['approver', 'platform', 'security'];

export const WHO_DECIDES_RELEASE = `A release is decided by ${rolesPhrase(RELEASE_DECIDE_ROLES)}, by a person who holds the tenant of every cell that uses the pipeline.`;

/** The two-person rule, said beside every decision. Whether it stops the caller is the API's to say (`approve_refusal`). */
export const TWO_PERSON_NOTE =
  'Two people: whoever proposed a change that was approved for this Workstream in the last 30 days cannot approve the release, because it may carry that change. Another person approves it. Rejecting is open to everyone who may decide.';

const NOT_ENABLED_LEAD = 'No decision is offered here: the configuration of this portal does not switch release approval on.';
export const NOT_ENABLED_NOTE = `${NOT_ENABLED_LEAD} The approval can be answered in AWS CodePipeline.`;

/**
 * The rule by which the API takes no approval for what the pipeline is (`REL-05-N` at the end
 * of `approve_refusal`): its canary takes the production approval only from the approver the
 * pipeline names, with the release receipt as the approval's summary, or whether it does is
 * not known. An approval is then open to nobody through the portal, whoever asks. A rejection
 * is.
 */
export const RECEIPT_RULE = 'REL-05';

/**
 * Said in place of `NOT_ENABLED_NOTE` for such a pipeline. Nobody is sent to AWS CodePipeline
 * to approve there: an approval by anyone but that approver fails the execution.
 */
export const NOT_ENABLED_RECEIPT_NOTE = `${NOT_ENABLED_LEAD} In AWS CodePipeline an approval of this pipeline may be taken only from the approver the pipeline names, with the release receipt as its summary.`;

/**
 * Said beside Reject where the API refuses the approval by that rule. A rejection weighs more
 * there than in another pipeline: the canary takes exactly one answer to the approval of an
 * execution, so a stage that is retried after a rejection cannot be released either. Worded so
 * that it holds in both cases of the rule: the pipeline is of that kind, and that is not known.
 */
export const RECEIPT_REJECTION_NOTE =
  'In a pipeline that takes its production approval only with a release receipt, a rejection is final for the execution: exactly one answer to the approval is taken, so a retry of the stage cannot release it either. A release then starts again as a new execution.';
export const NO_AUTHORITY_NOTE = `Deciding a release needs the release approval authority, which you do not hold. ${WHO_DECIDES_RELEASE}`;
export const NO_EVIDENCE_NOTE =
  'The API sent no evidence reference for this approval, so no decision can be taken here: a decision names the evidence it was taken on.';
export const NO_CELL_NOTE =
  'The API did not name the cell whose pipeline holds this approval, so no decision can be sent from here.';
export const JUST_DECIDED_NOTE =
  'A decision on this execution was sent from this page, and the pipeline still lists its approval as waiting. Read the evidence again to see whether it still does.';
/** Said beside the decision while the evidence is read again: nothing is decided on an answer that is about to be replaced. */
export const READING_AGAIN_NOTE = 'The evidence is being read again. A decision can be taken on what it shows then.';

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
  /** What a rejection is in this pipeline beyond what it is in every pipeline. Null where there is nothing more to say. */
  rejectNote: string | null;
}

const NOT_OFFERED: OfferedRelease = { decide: false, approve: false, reject: false, attest: false, note: null, approveNote: null, rejectNote: null };

/** A decision that was sent from this page and that the pipeline took. */
export interface SentDecision {
  /** The execution whose approval was answered. */
  executionId: string;
  /** When the pipeline service took the answer, as the API says it (ISO-8601, UTC). Null when it did not say. */
  decidedAt: string | null;
  /** When the answer to the decision arrived, by this browser's clock, in milliseconds. */
  sentAt: number;
  /**
   * True once the decision is behind the page: a read that followed it no longer listed its
   * approval as waiting, or the time a read can be behind for has passed.
   */
  settled: boolean;
}

/**
 * How long a second decision is held back at most while reads still list the approval that
 * was answered as waiting. A read can be behind the decision for a moment: the pipeline's
 * state is not updated in the instant of the answer. It is not behind for minutes, so a
 * person who reads the evidence again after that long is offered what waits. Should the
 * approval have been answered all the same, the pipeline refuses the second answer.
 */
export const JUST_DECIDED_HOLD_MS = 120_000;

/**
 * Whether the approval that waits is still the one a decision was sent for from this page:
 * the read can be older than the decision, and would offer the decision a second time. It is
 * no longer that approval once a read has shown it gone (`settled`), and when it began to wait
 * after the pipeline took the answer: the stage was retried, and the same execution asks again.
 */
export function awaitsSentDecision(sent: SentDecision | null | undefined, runs: Pick<EvalRuns, 'pending_approval' | 'release_approval'> | null | undefined): boolean {
  if (!sent || sent.settled) return false;
  const pending = pendingApproval(runs);
  if (releaseState(runs) !== 'waiting' || !pending || pending.execution_id !== sent.executionId) return false;
  const since = Date.parse(pending.waiting_since ?? '');
  const taken = Date.parse(sent.decidedAt ?? '');
  // Both times are needed to tell a new approval from the one that was answered.
  return !(Number.isFinite(since) && Number.isFinite(taken) && since > taken);
}

/**
 * The decision that was sent, as it stands when the person asks for the evidence again at
 * `now` (this browser's clock, in milliseconds): settled once the hold has passed.
 */
export function afterHold(sent: SentDecision | null, now: number): SentDecision | null {
  if (!sent || sent.settled) return sent;
  return now - sent.sentAt >= JUST_DECIDED_HOLD_MS ? { ...sent, settled: true } : sent;
}

/**
 * The decision that was sent, as it stands after a read of the evidence. It is settled once
 * the read says that no production approval waits (nothing waits, or the pipeline is paused at
 * a step the portal does not decide), or that what waits is not the approval that was
 * answered. A read that does not say whether an approval waits (it failed, the state is not
 * readable or not known, an approval is in progress that cannot be told from this one)
 * settles nothing.
 */
export function afterRead(sent: SentDecision | null, runs: Pick<EvalRuns, 'pending_approval' | 'release_approval'> | null | undefined): SentDecision | null {
  if (!sent || sent.settled) return sent;
  // Only these three states say whether a production approval waits, and which.
  const state = releaseState(runs);
  if (state !== 'none' && state !== 'waiting' && state !== 'paused_elsewhere') return sent;
  return awaitsSentDecision(sent, runs) ? sent : { ...sent, settled: true };
}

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
 *
 * An approval the API refuses by `RECEIPT_RULE` is refused for what the pipeline is. The page
 * then says that approving is not open through the portal, and not that it is not open to the
 * person, says what a rejection is there, and sends nobody to AWS CodePipeline to approve.
 */
export function offeredRelease(input: {
  features: ReleaseFeatures | null | undefined;
  user: { can_approve_release?: unknown } | null | undefined;
  runs: Pick<EvalRuns, 'pending_approval' | 'release_evidence' | 'release_approval'> | null | undefined;
  /** The decision that was sent from this page, when one was. */
  sent?: SentDecision | null;
}): OfferedRelease {
  const { features, user, runs } = input;
  const pending = pendingApproval(runs);
  if (releaseState(runs) !== 'waiting' || !pending) return NOT_OFFERED;
  if (awaitsSentDecision(input.sent, runs)) return { ...NOT_OFFERED, note: JUST_DECIDED_NOTE };
  const approval: Partial<ReleaseApproval> = runs?.release_approval ?? {};
  const byReceipt = refusalRule(approval.approve_refusal) === RECEIPT_RULE;
  if (!releaseEnabled(features)) return { ...NOT_OFFERED, note: byReceipt ? NOT_ENABLED_RECEIPT_NOTE : NOT_ENABLED_NOTE };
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
    approveNote: approve
      ? null
      : (refusal(byReceipt ? 'Approving is not open through the portal:' : 'Approving is not open to you:', approval.approve_refusal) ?? 'Approving is not open to you. Rejecting is.'),
    rejectNote: !approve && reject && byReceipt ? RECEIPT_REJECTION_NOTE : null,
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

// --- What a person entered, and the approval it was entered for ----------------------------------

/**
 * Names exactly what a person is shown beside a decision: the execution that waits and the
 * evidence of it. Null when nothing waits, or when the evidence carries no well-formed
 * reference: there is then nothing a statement could be about.
 */
export function evidenceKey(runs: Pick<EvalRuns, 'pending_approval' | 'release_evidence'> | null | undefined): string | null {
  const pending = pendingApproval(runs);
  const raw = runs?.release_evidence?.evidence_sha256;
  const hash = typeof raw === 'string' ? raw.trim() : '';
  return pending && shortSha256(hash) !== null ? `${pending.execution_id}\u0000${hash}` : null;
}

/**
 * The reason and the statement a person entered, each with what it was entered for. They are
 * held this way, and not as a text and a tick of their own, so that neither can be carried to
 * an approval it was not given for: a page that reads the evidence again can find another
 * execution waiting, with other evidence.
 */
export interface DecisionEntry {
  /** The execution the reason was typed for. Null: none was typed. */
  reasonFor: string | null;
  reason: string;
  /** The evidence the statement was ticked for (`evidenceKey`). Null: it is not ticked. */
  attestedFor: string | null;
}

export const NO_ENTRY: DecisionEntry = { reasonFor: null, reason: '', attestedFor: null };

/**
 * What was entered, as far as it was entered for the approval that is shown now. The reason
 * belongs to the execution: it stays while the same execution waits. The statement that the
 * evidence was reviewed belongs to that evidence: it stands only for the same execution with
 * the same evidence reference, so evidence that changed has to be reviewed, and stated, again.
 */
export function enteredFor(entry: DecisionEntry, runs: Pick<EvalRuns, 'pending_approval' | 'release_evidence'> | null | undefined): { reason: string; attested: boolean } {
  const execution = pendingApproval(runs)?.execution_id ?? null;
  const evidence = evidenceKey(runs);
  return {
    reason: execution !== null && entry.reasonFor === execution ? entry.reason : '',
    attested: evidence !== null && entry.attestedFor === evidence,
  };
}

/** The entry after the person typed a reason for the approval that is shown. */
export function withReason(entry: DecisionEntry, runs: Pick<EvalRuns, 'pending_approval' | 'release_evidence'> | null | undefined, reason: string): DecisionEntry {
  return { ...entry, reasonFor: pendingApproval(runs)?.execution_id ?? null, reason };
}

/** The entry after the person ticked, or unticked, the statement for the evidence that is shown. */
export function withAttestation(entry: DecisionEntry, runs: Pick<EvalRuns, 'pending_approval' | 'release_evidence'> | null | undefined, ticked: boolean): DecisionEntry {
  return { ...entry, attestedFor: ticked ? evidenceKey(runs) : null };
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
export function releaseMessage(
  decision: 'approve' | 'reject',
  result: Pick<ReleaseDecisionResult, 'outcome'> | null | undefined,
  /** What the API said was deployed before the approval the decision was sent for, when it said. */
  before?: BeforeApproval | null,
): ReleaseMessage {
  const outcome = (result?.outcome ?? '').trim().toLowerCase();
  if (outcome === '' || outcome === 'allowed') {
    if (decision === 'approve') {
      return { tone: 'done', text: 'The approval was handed to the pipeline. The execution goes on with what follows the approval in the production stage.' };
    }
    // A rejection takes nothing back. What the API said was deployed before it is said again, in the API's words.
    const rejected = `The rejection was handed to the pipeline. The execution fails at the approval, and ${REJECTION_HOLDS}`;
    if (!before) return { tone: 'done', text: rejected };
    return {
      tone: 'done',
      text: before.sentences.length === 0 ? `${rejected} ${before.lead}` : `${rejected} As the API read this execution before the decision: ${before.sentences.join(' ')}`,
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
  /** What the pipeline was told: `Approved` or `Rejected`. Empty for an answer it did not take, or is not known to have taken. */
  told: string;
  /** What else the event says of the pipeline, in words: that it did not take the answer, or that it is not known whether it did. */
  pipelineNote: string;
  execution: string;
  reason: string;
}

/** Said under the history: what it lists, and what it cannot list. */
export const HISTORY_SCOPE_NOTE =
  'Only decisions taken through the portal are listed. An approval that was answered in the AWS CodePipeline console is not in this history.';

/** Said of a decision of which it is not known whether the pipeline received it. */
export const NOT_CONFIRMED = 'Not known whether the pipeline received it';
/** Said of an answer the pipeline service refused: the approval was left as it was, waiting. */
export const NOT_TAKEN = 'The pipeline refused this answer, and the approval was left waiting';
/** Said of a failure that carries no status: the approval was not there to be answered any more. */
export const NOT_DECIDED = 'Nothing was decided by this request';

const ANSWERS: Record<string, string> = { approved: 'Approved', rejected: 'Rejected' };

/**
 * What an event says of the pipeline. `status_after` is what became of the approval, never
 * what the pipeline was told: the pipeline was told an answer only by a decision it took, a
 * result that says `allowed` and carries the answer. A failure records `InProgress` when the
 * pipeline service refused the answer and the approval still waited, `unknown` when it is not
 * known whether the answer arrived, and nothing when the approval was not there to be
 * answered any more (somebody else answered it, it expired, or the pipeline no longer has
 * it). Any other word is shown as recorded.
 */
function pipelineWord(event: ReleaseDecisionEvent): { told: string; note: string } {
  const after = (event.status_after ?? '').trim();
  const word = after.toLowerCase();
  if (word === '') return { told: '', note: event.phase === 'result' && event.outcome === 'failed' ? NOT_DECIDED : '' };
  if (word === 'unknown') return { told: '', note: NOT_CONFIRMED };
  const answer = Object.prototype.hasOwnProperty.call(ANSWERS, word) ? ANSWERS[word] : null;
  if (answer && event.phase === 'result' && event.outcome === 'allowed') return { told: answer, note: '' };
  if (word === 'inprogress') return { told: '', note: NOT_TAKEN };
  return { told: '', note: `Status recorded: ${after}` };
}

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
      const pipeline = pipelineWord(e);
      return {
        key: e.event_id,
        at: e.at,
        actor: e.actor_label ?? '',
        role: e.actor_role ?? '',
        action: e.action,
        outcome: e.phase === 'result' ? e.outcome : 'incomplete',
        told: pipeline.told,
        pipelineNote: pipeline.note,
        execution: (e.execution_id ?? '').trim(),
        reason: e.reason ?? '',
      };
    });
}
