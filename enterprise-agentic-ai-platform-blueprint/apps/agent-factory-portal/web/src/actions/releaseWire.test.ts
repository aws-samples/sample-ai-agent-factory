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
import { evidenceRows, offeredRelease, releaseHistoryRows, releaseMessage, releaseRequest, releaseState, stateNote } from './releaseView';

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
    expect(offered(answer)).toEqual({ decide: true, approve: true, reject: true, attest: false, note: null, approveNote: null });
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

  it('asks for the attestation in a pipeline that has no evaluation gate, and sends it only with an approval that carries it', () => {
    const answer = read('waiting.no-gate');
    expect(offered(answer)).toMatchObject({ decide: true, approve: true, reject: true, attest: true });
    expect(row(answer, 'evaluation_gate')?.lines).toEqual(['This pipeline has no evaluation gate. An approval then needs a statement that the evidence was reviewed.']);
    expect(drawn(answer).match(/type="checkbox"/g)).toHaveLength(1);
    expect(releaseRequest('approve', answer, 'Reviewed the evidence with the owners.', true)?.body.evidence_attested).toBe(true);
    expect(releaseRequest('reject', answer, 'Reviewed the evidence with the owners.', true)?.body).not.toHaveProperty('evidence_attested');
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
    const title: Record<number, string> = {
      403: FORBIDDEN_TITLE,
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
});
