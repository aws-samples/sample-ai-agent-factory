// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { ApiRequestError, formatApiErrorDetail } from '../api/client';
import type { EvalRuns } from '../api/client';
import { showsReleaseApproval } from '../components/governance/agent-tabs/evaluationsLogic';
import { FeaturesProvider } from '../config/features';
import { UserProvider } from '../contexts/UserContext';
import type { ApiError } from '../types';
import { AUTHORITY_RULES, REFUSED_TITLE, refusalRule } from './decisionRules';
import ReleaseApprovalPanel from './ReleaseApprovalPanel';
import { FORBIDDEN_TITLE } from './registrationsClient';
import {
  RELEASE_CHANGED_TITLE,
  RELEASE_INVALID_TITLE,
  RELEASE_NOT_CONFIRMED_TITLE,
  RELEASE_NOT_FOUND_TITLE,
  classifyReleaseFailure,
  type ReleaseDecisionResult,
} from './releaseClient';
import {
  DEPLOYED_BEFORE_LEAD,
  HISTORY_SCOPE_NOTE,
  NOTHING_DEPLOYED_BEFORE,
  PAUSED_ANSWERED_ONE,
  PAUSED_ANSWERED_SEVERAL,
  RECEIPT_REJECTION_NOTE,
  RECEIPT_RULE,
  WAITING_SINCE_NOT_KNOWN,
  beforeApproval,
  evidenceRows,
  offeredRelease,
  releaseHistoryRows,
  releaseMessage,
  releaseRequest,
  releaseState,
  stateNote,
  waitingSince,
} from './releaseView';

/**
 * The release approval rules of the front end, run on what the API itself answers. The API's
 * suite holds the files of `api/tests/fixtures/wire-release` equal to what the application
 * answers on its test fleet: the release evidence of an agent in every state, the answer to a
 * decision, and each refusal. They are read here as they are, when they are in the tree beside
 * the front end, so nothing is copied and nothing can go stale: an answer the API changes is
 * the answer these tests run on. The tests beside this one (`release.test.ts`) cover every
 * rule with answers written for it, and do not need the API's files.
 */
const apiFiles = import.meta.glob('../../../api/tests/fixtures/wire-release/*.json', { eager: true, import: 'default' }) as Record<string, unknown>;
const answers = Object.fromEntries(Object.entries(apiFiles).map(([path, answer]) => [path.slice(path.lastIndexOf('/') + 1), answer]));
const hasApi = Object.keys(answers).length > 0;

const ON = { governedActions: true, releaseApproval: true };
const reads = Object.entries(answers).filter(([name]) => name.startsWith('evals-runs.')) as [string, EvalRuns][];
const read = (name: string) => answers[`evals-runs.${name}.json`] as EvalRuns;
const decisions = Object.entries(answers).filter(([name]) => name.startsWith('release-decision.')) as [string, { status: number; body: ReleaseDecisionResult }][];
const refusals = Object.entries(answers).filter(([name]) => name.startsWith('release-refusal.')) as [string, { status: number; body: ApiError }][];

/** A refusal as the API client hands it to a page: the status, and the body's sentence. */
function thrown(answer: { status: number; body: ApiError }): ApiRequestError {
  return new ApiRequestError(formatApiErrorDetail(answer.body.detail, `Request failed with status code ${answer.status}`), answer.status, answer.body.detail, answer.body);
}

const offered = (answer: EvalRuns) => offeredRelease({ features: ON, user: null, runs: answer });
const row = (answer: EvalRuns, key: string) => evidenceRows(answer.release_evidence).find((candidate) => candidate.key === key);
const drawn = (answer: EvalRuns) =>
  renderToStaticMarkup(createElement(UserProvider, null, createElement(FeaturesProvider, { value: ON }, createElement(ReleaseApprovalPanel, { runs: answer, onDecided: () => undefined }))));
const buttons = (markup: string) => [...markup.matchAll(/<button\b([^>]*)>([^<]*)<\/button>/g)].map((m) => `${m[2]}${/\sdisabled=""/.test(m[1]) ? ' (disabled)' : ''}`);
/** What a person reads of a drawn panel: its text, without the markup. */
const textOf = (markup: string) =>
  markup
    .replace(/<[^>]+>/g, ' ')
    .replace(/&#x27;/g, "'")
    .replace(/&quot;/g, '"')
    .replace(/&amp;/g, '&')
    .replace(/\s+/g, ' ')
    .replace(/ ([.,:;])/g, '$1')
    .trim();
/** The answers in which an approval waits. */
const waitingReads = reads.filter(([, answer]) => answer.pending_approval);

describe.skipIf(!hasApi)('the release evidence the API answers', () => {
  it('is read in every file: the files answer one of the three things the front end reads', () => {
    expect(reads.length).toBeGreaterThan(0);
    expect(decisions.length).toBeGreaterThan(0);
    expect(refusals.length).toBeGreaterThan(0);
    expect(reads.length + decisions.length + refusals.length).toBe(Object.keys(answers).length);
  });

  it.each(reads)('%s: the state is one the page has wording for, and every fact of the evidence has its own wording', (_name, answer) => {
    expect(releaseState(answer)).not.toBe('unknown');
    // No fact is left to the row for facts the page does not know.
    expect(evidenceRows(answer.release_evidence).filter((candidate) => candidate.key.startsWith('fact:'))).toEqual([]);
    // What the page draws for it never holds the whole evidence hash, and draws without a fault.
    const markup = drawn(answer);
    const hash = answer.release_evidence?.evidence_sha256 ?? '';
    if (hash) expect(markup).not.toContain(hash);
    // The answer has no field for the token of an approval, at any depth: there is none to draw.
    expect(JSON.stringify(answer)).not.toMatch(/"[a-z_]*token[a-z_]*"\s*:/i);
  });

  it('offers both decisions to a person the API says may take them, and addresses the request to the cell', () => {
    const answer = read('waiting.approver');
    expect(releaseState(answer)).toBe('waiting');
    expect(offered(answer)).toEqual({ decide: true, approve: true, reject: true, attest: false, note: null, approveNote: null, rejectNote: null });
    const pending = answer.pending_approval!;
    expect(releaseRequest('approve', answer, 'Reviewed the evidence with the owners.', false)).toEqual({
      agentId: pending.cell!.agent_id,
      body: {
        tenant_id: pending.cell!.tenant_id,
        environment: pending.cell!.environment,
        execution_id: pending.execution_id,
        reason: 'Reviewed the evidence with the owners.',
        evidence_sha256: answer.release_evidence!.evidence_sha256,
      },
    });
    // The id in the path is the Workstream's, not the agent's id of the inventory.
    expect(pending.cell!.agent_id).not.toBe(answer.release_evidence!.agent_id);
    expect(buttons(drawn(answer))).toEqual(['Approve release', 'Reject release']);
  });

  it('words the evidence of the API’s test fleet fact by fact', () => {
    const answer = read('waiting.approver');
    expect(evidenceRows(answer.release_evidence).map((candidate) => candidate.key)).toEqual(['agent', 'source', 'evaluation_gate', 'registration', 'risk', 'contained', 'approved_proposals', 'not_included']);
    expect(row(answer, 'agent')?.lines).toEqual(['alpha-agent', 'Workstream cell ws1/alpha-agent (nonprod)']);
    expect(row(answer, 'evaluation_gate')).toMatchObject({ lines: ['Succeeded', 'regression pass rate 100 %'], attention: false });
    expect(row(answer, 'registration')?.lines).toEqual(['Approved', 'Review due by 2099-12-31', 'Not reviewed yet']);
    expect(row(answer, 'risk')?.lines).toEqual(['Medium', 'Reasons: DATA_CONFIDENTIAL, INACTIVE']);
    // The fleet's containment flag is not known, and is said so, never as "not contained".
    expect(row(answer, 'contained')).toMatchObject({ lines: ['Not known'], attention: true });
    expect(row(answer, 'approved_proposals')).toMatchObject({ label: 'Changes approved for this Workstream in the last 30 days', lines: ['Proposal proposal-ws1-0001, approved 2026-11-29'] });
    expect(row(answer, 'not_included')?.lines).toEqual(answer.release_evidence!.not_included);
  });

  it('offers nothing to a role that may not decide, or to a person who does not hold the pipeline’s tenant, and says why in the API’s words', () => {
    for (const name of ['waiting.developer', 'waiting.other-tenant']) {
      const answer = read(name);
      const refusal = answer.release_approval!.reject_refusal!;
      expect(refusal).toContain('(REL-01-N)');
      expect(offered(answer)).toMatchObject({ decide: false, approve: false, reject: false, note: `No decision on this release is open to you: ${refusal}.` });
      const markup = drawn(answer);
      expect(buttons(markup)).toEqual([]);
      // The evidence is shown all the same: it is the same for every person who reads the agent.
      expect(markup).toContain('Evidence for this decision');
    }
  });

  it('keeps Reject open for the proposer of an approved change, and shows Approve disabled with the two-person rule beside it', () => {
    const answer = read('waiting.proposer');
    const refusal = answer.release_approval!.approve_refusal!;
    expect(refusal).toContain('(REL-03-N)');
    expect(offered(answer)).toMatchObject({ decide: true, approve: false, reject: true, approveNote: `Approving is not open to you: ${refusal}.` });
    expect(buttons(drawn(answer))).toEqual(['Approve release (disabled)', 'Reject release']);
  });

  it('keeps Reject open when the evaluation gate failed or could not be read, and says which in the evidence', () => {
    const failed = read('waiting.gate-failed');
    expect(offered(failed)).toMatchObject({ decide: true, approve: false, reject: true });
    expect(offered(failed).approveNote).toContain('(REL-04-N)');
    expect(row(failed, 'evaluation_gate')).toMatchObject({ lines: ['Failed', 'regression pass rate 100 %'], attention: true });
    const unread = read('waiting.gate-not-read');
    expect(offered(unread)).toMatchObject({ decide: true, approve: false, reject: true });
    expect(row(unread, 'evaluation_gate')).toMatchObject({ lines: ['The runs of the gate in this execution could not be read, so its result is not known.'], attention: true });
  });

  it('keeps Reject open in a pipeline that takes its production approval only with a release receipt, and says that approving is not open through the portal (REL-05)', () => {
    // The same person and the same pipeline as `waiting.approver`, but for what the declaration of the pipeline says.
    const open = read('waiting.approver');
    const receiptReads = reads.filter(([, answer]) => refusalRule(answer.release_approval?.approve_refusal) === RECEIPT_RULE);
    // Three answers: the pipeline is of that kind, its declaration could not be read, and it was read and does not tell.
    expect(receiptReads.map(([name]) => name).sort()).toEqual([
      'evals-runs.waiting.receipt-not-read.json',
      'evals-runs.waiting.receipt-not-told.json',
      'evals-runs.waiting.receipt.json',
    ]);
    for (const [name, answer] of receiptReads) {
      const refusal = answer.release_approval!.approve_refusal!;
      expect(releaseState(answer)).toBe('waiting');
      expect(answer.release_approval).toMatchObject({ can_approve: false, can_reject: true, reject_refusal: null });
      expect(offered(answer)).toEqual({
        decide: true,
        approve: false,
        reject: true,
        attest: false,
        note: null,
        approveNote: `Approving is not open through the portal: ${refusal}.`,
        rejectNote: RECEIPT_REJECTION_NOTE,
      });
      const markup = drawn(answer);
      const page = textOf(markup);
      expect(buttons(markup)).toEqual(['Approve release (disabled)', 'Reject release']);
      expect(page).toContain(`Approving is not open through the portal: ${refusal}.`);
      expect(page).toContain(RECEIPT_REJECTION_NOTE);
      // Nobody is sent to the pipeline's console to approve there. The one sentence of the page that names the
      // console says what the history under the panel does not list, and sends nobody anywhere.
      expect(page).toContain(HISTORY_SCOPE_NOTE);
      expect(page.split(HISTORY_SCOPE_NOTE).join('')).not.toMatch(/console/i);
      expect(page).not.toContain('can be answered in AWS CodePipeline');
      // What waits and the evidence beside it are what every other person is shown.
      expect(answer.pending_approval).toEqual(open.pending_approval);
      expect(answer.release_evidence).toEqual(open.release_evidence);
      // A rejection is addressed like any other; an approval is not built into a request the page would send.
      expect(releaseRequest('reject', answer, 'Reviewed the evidence with the owners.', false)?.body.execution_id).toBe(answer.pending_approval!.execution_id);
      expect(name).toContain('receipt');
    }
    // Where the declaration could not be read, the API says so in a note of its own, which the view shows under the panel.
    const unread = read('waiting.receipt-not-read');
    expect((unread.warnings ?? []).filter((note) => note.startsWith('Whether this pipeline takes its production approval only with a release receipt is not known')).length).toBe(1);
    for (const name of ['waiting.receipt', 'waiting.receipt-not-told']) expect((read(name).warnings ?? []).filter((note) => note.includes('release receipt')).length).toBe(0);
    // An approval that is sent all the same is refused, and none of the three is headed as a matter of the person's
    // authority. A pipeline that is of that kind: a refusal about the request, in the sentence the read gave.
    const heads = (name: string) => {
      const answer = answers[`release-refusal.${name}.json`] as { status: number; body: ApiError };
      const failure = classifyReleaseFailure(thrown(answer), 'The release could not be approved');
      return { status: answer.status, title: failure.title, rule: refusalRule(failure.message), message: failure.message };
    };
    expect(heads('receipt')).toEqual({ status: 403, title: REFUSED_TITLE, rule: 'REL-05', message: read('waiting.receipt').release_approval!.approve_refusal });
    // A declaration that does not tell: refused by the same rule, as a release the page has to read again.
    expect(heads('receipt-not-told')).toEqual({
      status: 409,
      title: RELEASE_CHANGED_TITLE,
      rule: 'REL-05',
      message: read('waiting.receipt-not-told').release_approval!.approve_refusal,
    });
    // A declaration the function could not read: nothing was decided, like a state or a gate that could not be read.
    const notRead = heads('receipt-not-read');
    expect([notRead.status, notRead.title, notRead.rule]).toEqual([502, RELEASE_NOT_CONFIRMED_TITLE, null]);
    expect(notRead.message).toMatch(/^The declaration of the pipeline could not be read \(AccessDeniedException\), .* Nothing was decided\. A rejection can still be taken\.$/);
    expect(AUTHORITY_RULES.has(RECEIPT_RULE)).toBe(false);
  });

  it('asks for the attestation in a pipeline that has no evaluation gate, and sends it only with an approval that carries it', () => {
    const answer = read('waiting.no-gate');
    expect(offered(answer)).toMatchObject({ decide: true, approve: true, reject: true, attest: true });
    expect(row(answer, 'evaluation_gate')?.lines).toEqual(['This pipeline has no evaluation gate. An approval then needs a statement that the evidence was reviewed.']);
    expect(drawn(answer).match(/type="checkbox"/g)).toHaveLength(1);
    expect(releaseRequest('approve', answer, 'Reviewed the evidence with the owners.', true)?.body.evidence_attested).toBe(true);
    expect(releaseRequest('reject', answer, 'Reviewed the evidence with the owners.', true)?.body).not.toHaveProperty('evidence_attested');
  });

  it.each(waitingReads)(
    '%s: what the execution deployed before the approval is said in the API’s sentences as sent, and not at all where the API cannot tell (REL-WEB-1)',
    (_name, answer) => {
      const said = answer.pending_approval!.deployed_before;
      const before = beforeApproval(answer.pending_approval);
      const text = textOf(drawn(answer));
      if (said === null || said === undefined) {
        // The API could not tell: the page says nothing of it, also not that nothing was deployed.
        expect(before).toBeNull();
        expect(text).not.toContain(DEPLOYED_BEFORE_LEAD);
        expect(text).not.toContain(NOTHING_DEPLOYED_BEFORE);
      } else if (said.length === 0) {
        // No deployment action succeeded where production is: said as the API's word, and as about deployment actions.
        expect(before).toEqual({ lead: NOTHING_DEPLOYED_BEFORE, sentences: [] });
        expect(text).toContain(NOTHING_DEPLOYED_BEFORE);
        expect(text).not.toContain(DEPLOYED_BEFORE_LEAD);
      } else {
        // Each sentence is the API's, unchanged: it ends as a sentence and holds no account id to mask.
        expect(before).toEqual({ lead: DEPLOYED_BEFORE_LEAD, sentences: said });
        expect(text).toContain(`${DEPLOYED_BEFORE_LEAD} ${said.join(' ')}`);
        expect(text).not.toContain(NOTHING_DEPLOYED_BEFORE);
        for (const sentence of said) expect(sentence).not.toMatch(/\d{12}/);
      }
      // What a rejection does is said the same way for every approval action, whatever it is called.
      expect(text).toContain('Rejecting fails the execution at this approval, and nothing that follows the approval in the production stage runs. What the pipeline deployed before the approval stays as it is.');
      expect(text).not.toMatch(/production (stays|is left) (as it was|untouched|unchanged)/i);
    },
  );

  it('reads each of the three answers the API has for it: sentences, an empty list, and that it cannot tell (REL-WEB-1)', () => {
    const said = waitingReads.map(([, answer]) => answer.pending_approval!.deployed_before);
    // A Workstream with a Tool Gateway: its roles stage deployed to production before the approval.
    const withSentences = waitingReads.filter(([, answer]) => (answer.pending_approval!.deployed_before?.length ?? 0) > 0);
    expect(withSentences.length).toBeGreaterThan(0);
    expect(said.some((value) => Array.isArray(value) && value.length === 0)).toBe(true);
    expect(said.some((value) => value === null)).toBe(true);
    for (const [, answer] of withSentences) {
      const sentences = answer.pending_approval!.deployed_before!;
      const before = beforeApproval(answer.pending_approval);
      // After a rejection the message repeats what the API had said, as what was read before the decision.
      expect(releaseMessage('reject', { outcome: 'allowed' }, before).text).toBe(
        `The rejection was handed to the pipeline. The execution fails at the approval, and nothing that follows the approval in the production stage runs. What the pipeline deployed before the approval stays as it is. As the API read this execution before the decision: ${sentences.join(' ')}`,
      );
      // An approval lets the execution go on, and repeats none of it.
      expect(releaseMessage('approve', { outcome: 'allowed' }, before).text).not.toContain(sentences[0]);
    }
    // The name of the approval action decides nothing: an answer of the same action that the API could not read says nothing.
    const actions = new Set(withSentences.map(([, answer]) => answer.pending_approval!.action));
    const sameActionNotTold = waitingReads.filter(([, answer]) => actions.has(answer.pending_approval!.action) && answer.pending_approval!.deployed_before === null);
    for (const [, answer] of sameActionNotTold) expect(textOf(drawn(answer))).not.toContain(DEPLOYED_BEFORE_LEAD);
  });

  it.each(waitingReads)('%s: says since when the approval waits, or in words that the time is not known', (_name, answer) => {
    const pending = answer.pending_approval!;
    const page = textOf(drawn(answer));
    if (waitingSince(pending)) {
      expect(page).toContain(' waits for an answer, since ');
      expect(page).not.toContain(WAITING_SINCE_NOT_KNOWN);
    } else {
      // The API sends null where it could not read the time, and says why in a note of its own,
      // which the view shows under the panel. The panel says the fact where the time would stand.
      expect(pending.waiting_since).toBeNull();
      expect(page).toContain(` waits for an answer. ${WAITING_SINCE_NOT_KNOWN} Execution ${pending.execution_id}.`);
      expect(page).not.toContain(', since');
      expect((answer.warnings ?? []).filter((note) => note.startsWith('When this approval began to wait')).length).toBe(1);
    }
  });

  it('has both among the API’s answers: an approval with its time, and one whose time could not be read', () => {
    const times = waitingReads.map(([, answer]) => waitingSince(answer.pending_approval));
    expect(times.some((time) => time !== null)).toBe(true);
    expect(times.some((time) => time === null)).toBe(true);
    // The time of the evidence is the same value, and is not drawn a second time.
    for (const [, answer] of waitingReads) expect(answer.release_evidence?.waiting_since ?? null).toBe(answer.pending_approval!.waiting_since ?? null);
  });

  it('says that nothing waits, and lists the decisions taken before, refusals included', () => {
    const decided = read('decided');
    expect(stateNote(decided)?.heading).toBe('No approval waits');
    expect(offered(decided).decide).toBe(false);
    const rows = releaseHistoryRows(decided.release_decisions);
    // One row per decision: the result of the approval stands for its intent.
    expect(rows.map((candidate) => [candidate.action, candidate.outcome, candidate.told])).toEqual([
      ['release_approve', 'allowed', 'Approved'],
      ['release_approve', 'denied', ''],
      ['release_approve', 'denied', ''],
      ['release_approve', 'allowed', 'Approved'],
    ]);
    expect(rows[1].reason).toContain('(REL-02-N)');
    expect(rows[2].reason).toContain('(REL-03-N)');
    expect(buttons(drawn(decided))).toEqual([]);
  });

  it('says that the state could not be read, or that an approval cannot be decided here, and never that nothing waits', () => {
    const unread = read('not-readable');
    expect(stateNote(unread)).toEqual({
      heading: 'Not readable',
      body: `Whether a production approval of this agent’s pipeline waits could not be read. ${unread.release_approval!.detail}`,
    });
    const stuck = read('not-decidable');
    expect(stateNote(stuck)).toEqual({ heading: 'An approval is in progress and cannot be decided here', body: stuck.release_approval!.detail });
    for (const answer of [unread, stuck]) {
      expect(drawn(answer)).not.toContain('No approval waits');
      expect(buttons(drawn(answer))).toEqual([]);
    }
  });

  it('says where the pipeline is paused at a step the portal does not decide, in the pipeline’s own names, and offers nothing', () => {
    const pausedReads = reads.filter(([, answer]) => answer.release_approval?.state === 'paused_elsewhere');
    expect(pausedReads.map(([name]) => name).sort()).toEqual(['evals-runs.paused-elsewhere.json', 'evals-runs.paused-elsewhere.two-steps.json']);
    for (const [name, answer] of pausedReads) {
      const listed = answer.release_approval!.paused_at!;
      expect(listed.length).toBeGreaterThan(0);
      const note = stateNote(answer);
      // Every step the API lists is said, by its stage and its action, in the API's order.
      expect(note?.steps?.map((step) => step.name)).toEqual(listed.map((step) => `${step.action} in stage ${step.stage}`));
      expect(note?.steps?.map((step) => step.execution)).toEqual(listed.map((step) => step.execution_id));
      expect(note?.after).toBe(listed.length === 1 ? PAUSED_ANSWERED_ONE : PAUSED_ANSWERED_SEVERAL);
      const markup = drawn(answer);
      const page = textOf(markup);
      for (const step of listed) expect(page).toContain(`${step.action} in stage ${step.stage}. Execution ${step.execution_id}.`);
      expect(page).toContain('answered in the pipeline, in AWS CodePipeline, and not in the portal. No production approval waits, so there is nothing to decide here.');
      // No decision, no form, and nothing that reads as an approval that waits or as nothing at all.
      expect(offered(answer)).toEqual({ decide: false, approve: false, reject: false, attest: false, note: null, approveNote: null, rejectNote: null });
      expect(releaseRequest('approve', answer, 'Reviewed the evidence with the owners.', true)).toBeNull();
      expect(buttons(markup)).toEqual([]);
      expect(markup).not.toMatch(/<(button|textarea|input)\b/);
      expect(page).not.toContain('Waiting for approval');
      expect(page).not.toContain('No approval waits');
      // The API holds no time for such a step, and the page then says none.
      for (const step of listed) expect(step.since).toBeNull();
      expect(page).not.toContain(', since ');
      expect(name).toContain('paused-elsewhere');
    }
    // After an approval through the portal the execution went on to a review: that approval is listed under the note.
    const after = read('paused-elsewhere');
    expect(releaseHistoryRows(after.release_decisions)[0]).toMatchObject({ action: 'release_approve', outcome: 'allowed', told: 'Approved' });
    // A decision sent while the pipeline is paused is refused as a release that changed, and the sentence says where it is.
    const refusal = answers['release-refusal.paused-elsewhere.json'] as { status: number; body: ApiError };
    const failure = classifyReleaseFailure(thrown(refusal), 'The release could not be approved');
    expect(failure.title).toBe(RELEASE_CHANGED_TITLE);
    expect(failure.message).toContain(`the pipeline is paused at the manual approval ${after.release_approval!.paused_at![0].action} in stage Prod`);
    expect(refusalRule(failure.message)).toBe('REL-02');
  });

  it('draws nothing where release approval is not switched on, or the agent has no pipeline', () => {
    for (const name of ['not-active', 'no-pipeline']) {
      const answer = read(name);
      expect(showsReleaseApproval(answer)).toBe(false);
      expect(stateNote(answer)).toBeNull();
      expect(drawn(answer)).toBe('');
    }
    // The twin: every other answer has something to show.
    for (const [name, answer] of reads) {
      if (!name.includes('not-active') && !name.includes('no-pipeline')) expect(showsReleaseApproval(answer)).toBe(true);
    }
  });
});

describe.skipIf(!hasApi)('the answers to a decision the API gives', () => {
  it.each(decisions)('%s: the hand-over is claimed, and the fields the page reads are there', (name, answer) => {
    expect(answer.status).toBe(200);
    const decision = name.includes('rejected') ? 'reject' : 'approve';
    expect(releaseMessage(decision, answer.body).tone).toBe('done');
    expect(answer.body.request_id).toBeTruthy();
    expect(answer.body.summary).toContain(`Agent Factory Portal request ${answer.body.request_id}; role `);
    expect(answer.body.audit_complete).toBe(true);
  });

  it.each(refusals)('%s: is worded by its status, with the API’s sentence as sent', (_name, answer) => {
    const failure = classifyReleaseFailure(thrown(answer), 'The release could not be approved');
    // A 403 is headed as a matter of authority only where its rule is about who asks.
    const rule = refusalRule(typeof answer.body.detail === 'string' ? answer.body.detail : '');
    const title: Record<number, string> = {
      403: rule !== null && AUTHORITY_RULES.has(rule) ? FORBIDDEN_TITLE : REFUSED_TITLE,
      404: RELEASE_NOT_FOUND_TITLE,
      409: RELEASE_CHANGED_TITLE,
      422: RELEASE_INVALID_TITLE,
      502: RELEASE_NOT_CONFIRMED_TITLE,
      503: 'Nothing was changed',
    };
    expect(failure.title).toBe(title[answer.status]);
    if (typeof answer.body.detail === 'string') expect(failure.message).toBe(answer.body.detail);
    else expect(failure.otherErrors).toEqual(['reason: String should have at least 10 characters']);
    // The reference of a refusal that has one is shown; the 404 of a cell carries none.
    const sent = (answer.body as { request_id?: string }).request_id ?? null;
    expect(failure.requestId).toBe(answer.status === 422 || answer.status === 503 || answer.status === 404 ? null : sent);
    if (answer.status === 404) expect(sent).toBeNull();
  });

  it('covers every status the API documents for a refusal', () => {
    expect([...new Set(refusals.map(([, answer]) => answer.status))].sort()).toEqual([403, 404, 409, 422, 502, 503]);
  });

  it('heads the refusals of the role and of the proposer as a matter of authority, and those of the evaluation gate, the attestation and the release receipt as a refusal (W5R-05)', () => {
    const heading = (name: string) => {
      const answer = answers[`release-refusal.${name}.json`] as { status: number; body: ApiError } | undefined;
      return answer ? classifyReleaseFailure(thrown(answer), 'The release could not be approved').title : null;
    };
    // Each file is looked at only when the API has it: its name is the API's.
    for (const name of ['role', 'proposer']) if (heading(name) !== null) expect(heading(name)).toBe(FORBIDDEN_TITLE);
    for (const name of ['gate-failed', 'not-attested', 'receipt']) {
      // The API answers these 403 today. Should it answer them with another status, the heading is that status's own.
      const answer = answers[`release-refusal.${name}.json`] as { status: number } | undefined;
      if (answer?.status === 403) expect(heading(name)).toBe(REFUSED_TITLE);
      if (answer) expect(heading(name)).not.toBe(FORBIDDEN_TITLE);
    }
    // Every rule the API's refusals name is one this page sorts: about who asks, or about what is asked.
    const rules = refusals.map(([, answer]) => refusalRule(typeof answer.body.detail === 'string' ? answer.body.detail : '')).filter((rule): rule is string => rule !== null);
    expect(rules.length).toBeGreaterThan(0);
    for (const rule of rules) expect(['REL-01', 'REL-02', 'REL-03', 'REL-04', 'REL-05']).toContain(rule);
    expect(new Set(rules)).toEqual(new Set(['REL-01', 'REL-02', 'REL-03', 'REL-04', 'REL-05']));
  });
});
