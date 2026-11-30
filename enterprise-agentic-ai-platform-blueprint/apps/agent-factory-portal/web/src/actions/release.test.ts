// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, describe, expect, it, vi } from 'vitest';
import client, { ApiRequestError } from '../api/client';
import type { EvalRuns, ReleaseApproval, ReleaseDecisionEvent, ReleaseEvidence } from '../api/client';
import tabSrc from '../components/governance/agent-tabs/EvaluationsTab.tsx?raw';
import { NOTHING_READ, explainsNoEvidence, showsReleaseApproval } from '../components/governance/agent-tabs/evaluationsLogic';
import { FeaturesProvider, type PortalFeatures } from '../config/features';
import { UserProvider } from '../contexts/UserContext';
import { REFRESH_HINT } from './ActionFailurePanel';
import ReleaseApprovalPanel from './ReleaseApprovalPanel';
import panelSrc from './ReleaseApprovalPanel.tsx?raw';
import { CONFLICT_TITLE, FORBIDDEN_TITLE } from './registrationsClient';
import {
  RELEASE_CHANGED_TITLE,
  RELEASE_NOT_CONFIRMED_TITLE,
  RELEASE_NOT_FOUND_TITLE,
  classifyReleaseFailure,
  releaseApi,
} from './releaseClient';
import {
  ATTEST_HINT,
  ATTEST_MISSING,
  DECISION_EFFECTS,
  JUST_DECIDED_NOTE,
  NOT_CONFIRMED,
  NOT_ENABLED_NOTE,
  NOT_KNOWN,
  NO_AUTHORITY_NOTE,
  NO_CELL_NOTE,
  NO_EVIDENCE_NOTE,
  RECORD_NOTE,
  TWO_PERSON_NOTE,
  WAITING_UNNAMED_NOTE,
  WHO_DECIDES_RELEASE,
  approvalName,
  evidenceRows,
  factLabel,
  offeredRelease,
  pendingApproval,
  releaseActionLabel,
  releaseAddress,
  releaseEnabled,
  releaseHistoryRows,
  releaseMessage,
  releaseRequest,
  releaseState,
  stateNote,
} from './releaseView';

const SHA = 'cd'.repeat(32);
const EXECUTION = '11111111-2222-4333-8444-555555555555';
const REASON = 'The evaluation gate passed and the owner confirmed the change.';
const ON = { governedActions: true, releaseApproval: true };

const CELL = { tenant_id: 'ws1', agent_id: 'orders-assistant', environment: 'prod' };

const EVIDENCE: ReleaseEvidence = {
  agent_id: 'Rec0000000A1',
  agent_name: 'orders-assistant',
  cell: CELL,
  pipeline_name: 'ws1-orders-workload',
  execution_id: EXECUTION,
  stage: 'Prod',
  action: 'ProdGatewayApproval',
  waiting_since: '2026-11-30T03:00:00Z',
  source_revision: 'a1b2c3d4',
  source_summary: 'Add the returns tool',
  evaluation_gate: { in_pipeline: true, read: true, status: 'Succeeded', summary: 'All checks passed', started_at: null, finished_at: '2026-11-30T02:55:00Z' },
  registration: { registered: true, status: 'APPROVED', lifecycle_state: 'approved', review_by: '2027-05-01', last_reviewed_at: '2026-11-01T10:00:00Z' },
  risk_level: 'low',
  risk_reasons: [],
  contained: false,
  approved_proposals: [{ proposal_id: 'p-0001', approved_at: '2026-11-20T09:00:00Z' }],
  proposals_read: true,
  proposals_window_days: 30,
  not_included: ['The tools and the policy mode of the Workstream’s Tool Gateways in nonproduction and in production.'],
  evidence_sha256: SHA,
};

function runs(over: Partial<EvalRuns> = {}, approval: Partial<ReleaseApproval> = {}): EvalRuns {
  return {
    runs: [],
    overrides: [],
    current_digest: null,
    current_run: null,
    pending_approval: { execution_id: EXECUTION, stage: 'Prod', action: 'ProdGatewayApproval', waiting_since: '2026-11-30T03:00:00Z', pipeline_name: 'ws1-orders-workload', cell: CELL },
    release_evidence: EVIDENCE,
    release_approval: { state: 'waiting', can_approve: true, can_reject: true, approve_refusal: null, reject_refusal: null, attestation_required: false, ...approval },
    release_decisions: [],
    ...over,
  };
}

const NOTHING: EvalRuns = { runs: [], overrides: [], current_digest: null, current_run: null };

describe('releaseApi', () => {
  afterEach(() => vi.restoreAllMocks());

  it('writes with POST only, to the release of the cell’s agent id, with the documented body', async () => {
    const post = vi.spyOn(client, 'post').mockResolvedValue({ data: {} });
    const get = vi.spyOn(client, 'get').mockResolvedValue({ data: {} });
    const body = { tenant_id: 'ws1', environment: 'prod', execution_id: EXECUTION, reason: REASON, evidence_sha256: SHA };
    await releaseApi.approve('orders-assistant', { ...body, evidence_attested: true });
    await releaseApi.reject('orders/assistant', body);
    expect(post.mock.calls).toEqual([
      ['/agents/orders-assistant/release/approve', { ...body, evidence_attested: true }],
      ['/agents/orders%2Fassistant/release/reject', body],
    ]);
    expect(get).not.toHaveBeenCalled();
  });

  it('words a 409 as a release that changed, a 404 as a release that was not found and a 502 as a decision that was not confirmed', () => {
    const conflict = { detail: 'the production approval that waits is for another execution than the one that was reviewed; read the release evidence again (REL-02-N)', request_id: 'req-1' };
    expect(classifyReleaseFailure(new ApiRequestError(conflict.detail, 409, conflict.detail, conflict), 'fallback')).toMatchObject({
      kind: 'conflict',
      title: RELEASE_CHANGED_TITLE,
      message: conflict.detail,
      requestId: 'req-1',
    });
    expect(RELEASE_CHANGED_TITLE).not.toBe(CONFLICT_TITLE);
    expect(classifyReleaseFailure(new ApiRequestError('Agent not found', 404), 'fallback')).toMatchObject({ kind: 'not_found', title: RELEASE_NOT_FOUND_TITLE });
    const unsure = 'It is not known whether the pipeline received the decision (InternalFailure). Look at the pipeline’s approval before deciding again.';
    expect(classifyReleaseFailure(new ApiRequestError(unsure, 502, unsure, { detail: unsure, request_id: 'req-2' }), 'fallback')).toMatchObject({
      kind: 'other',
      title: RELEASE_NOT_CONFIRMED_TITLE,
      message: unsure,
      requestId: 'req-2',
    });
  });

  it('leaves every other failure as every action words it', () => {
    const refused = 'the proposer of a change that was approved for this Workstream in the last 30 days cannot approve its release (REL-03-N)';
    expect(classifyReleaseFailure(new ApiRequestError(refused, 403, refused, { detail: refused }), 'fallback')).toMatchObject({ kind: 'forbidden', title: FORBIDDEN_TITLE, message: refused });
    expect(classifyReleaseFailure(new ApiRequestError('The audit trail could not be written', 503), 'fallback')).toMatchObject({ kind: 'unavailable', title: 'Nothing was changed' });
    expect(classifyReleaseFailure(new Error('offline'), 'The release could not be approved')).toMatchObject({ kind: 'other', title: 'The release could not be approved' });
  });
});

describe('whether an approval waits', () => {
  it('needs both switches of the deployment to offer a decision', () => {
    expect(releaseEnabled(ON)).toBe(true);
    expect(releaseEnabled({ governedActions: true })).toBe(false);
    expect(releaseEnabled({ releaseApproval: true })).toBe(false);
    for (const value of ['true', 1, {}]) expect(releaseEnabled({ governedActions: true, releaseApproval: value })).toBe(false);
    for (const features of [null, undefined, {}]) expect(releaseEnabled(features)).toBe(false);
  });

  it('reads the approval that waits only when it names its execution', () => {
    expect(pendingApproval(runs())?.execution_id).toBe(EXECUTION);
    expect(pendingApproval(NOTHING)).toBeNull();
    expect(pendingApproval({ pending_approval: null })).toBeNull();
    expect(pendingApproval({ pending_approval: { execution_id: '  ' } })).toBeNull();
    expect(pendingApproval({ pending_approval: 'waiting' as never })).toBeNull();
    expect(approvalName({ stage: 'Prod', action: 'ProdApproval' })).toBe('ProdApproval in stage Prod');
    expect(approvalName({ stage: null, action: null })).toBe('A manual approval');
  });

  it('reads the six states of the API, and takes no word it does not know for one of them', () => {
    expect(releaseState(runs())).toBe('waiting');
    for (const state of ['none', 'not_readable', 'not_decidable', 'not_active', 'no_pipeline'] as const) {
      expect(releaseState(runs({ pending_approval: null, release_evidence: null }, { state }))).toBe(state);
    }
    expect(releaseState(runs({ pending_approval: null }, { state: 'paused' }))).toBe('unknown');
    // An answer of an API without release approval says nothing, and is read as not active.
    expect(releaseState(NOTHING)).toBe('not_active');
    expect(releaseState(null)).toBe('not_active');
    // An approval without a state word is still an approval that waits.
    expect(releaseState({ pending_approval: runs().pending_approval })).toBe('waiting');
  });

  it('does not read "waiting" without the approval that waits', () => {
    const unnamed = runs({ pending_approval: null, release_evidence: null });
    expect(releaseState(unnamed)).toBe('unknown');
    expect(stateNote(unnamed)).toEqual(WAITING_UNNAMED_NOTE);
    expect(offeredRelease({ features: ON, user: { can_approve_release: true }, runs: unnamed }).decide).toBe(false);
  });

  it('says in words that nothing waits, that the state is not readable, and that an approval cannot be decided here', () => {
    expect(stateNote(runs({ pending_approval: null }, { state: 'none' }))).toEqual({
      heading: 'No approval waits',
      body: 'No production approval of this agent’s pipeline waits for a decision.',
    });
    const unread = runs({ pending_approval: null }, { state: 'not_readable', error_code: 'AccessDeniedException', detail: 'The state of the pipeline could not be read (AccessDeniedException), so it is not known whether a production approval waits.' });
    expect(stateNote(unread)).toEqual({
      heading: 'Not readable',
      body: 'Whether a production approval of this agent’s pipeline waits could not be read. The state of the pipeline could not be read (AccessDeniedException), so it is not known whether a production approval waits.',
    });
    // Without a sentence the error code alone is said, closed as a sentence.
    expect(stateNote(runs({ pending_approval: null }, { state: 'not_readable', error_code: 'ThrottlingException' }))?.body).toBe(
      'Whether a production approval of this agent’s pipeline waits could not be read. ThrottlingException.',
    );
    const stuck = 'A production approval of this pipeline is in progress and cannot be decided here: the pipeline gives no token for it, or more than one waits. Decide it in the AWS CodePipeline console.';
    expect(stateNote(runs({ pending_approval: null }, { state: 'not_decidable', detail: stuck }))).toEqual({ heading: 'An approval is in progress and cannot be decided here', body: stuck });
    expect(stateNote(runs({ pending_approval: null }, { state: 'not_decidable' }))?.body).toContain('Decide it in the AWS CodePipeline console.');
    expect(stateNote(runs({ pending_approval: null }, { state: 'paused' }))?.heading).toBe('State of the approval not known');
  });

  it('says nothing where release approval is not at work for the agent, and nothing beside an approval that waits', () => {
    expect(stateNote(runs())).toBeNull();
    expect(stateNote(runs({ pending_approval: null }, { state: 'not_active', detail: 'Release approval is not switched on in this deployment.' }))).toBeNull();
    expect(stateNote(runs({ pending_approval: null }, { state: 'no_pipeline', detail: 'No pipeline name is configured for this agent’s cell.' }))).toBeNull();
    expect(stateNote(NOTHING)).toBeNull();
  });
});

describe('where the Release evidence view draws the panel', () => {
  it('draws it for an approval that waits, for a state that is worth saying, and for decisions taken before', () => {
    expect(showsReleaseApproval(runs())).toBe(true);
    for (const state of ['none', 'not_readable', 'not_decidable', 'paused']) {
      expect(showsReleaseApproval(runs({ pending_approval: null }, { state }))).toBe(true);
    }
    const decided = { event_id: 'e1', request_id: 'r1', at: '2026-11-29T10:00:00Z', phase: 'result', action: 'release_reject', outcome: 'allowed' };
    expect(showsReleaseApproval({ release_approval: { state: 'not_active' }, release_decisions: [decided] })).toBe(true);
  });

  it('draws nothing against an API without release approval, in a deployment that has it switched off, or for an agent with no pipeline', () => {
    expect(showsReleaseApproval(NOTHING)).toBe(false);
    expect(showsReleaseApproval(null)).toBe(false);
    expect(showsReleaseApproval({ release_approval: { state: 'not_active' }, release_decisions: [] })).toBe(false);
    expect(showsReleaseApproval({ release_approval: { state: 'no_pipeline' } })).toBe(false);
    expect(showsReleaseApproval({ release_approval: null, pending_approval: null })).toBe(false);
  });

  it('loads the panel only with governed actions on, and keeps a decision made here on screen after nothing waits any more', () => {
    expect(tabSrc).toContain("const ReleaseApprovalPanel = lazy(() => import('../../../actions/ReleaseApprovalPanel'));");
    expect(tabSrc).toContain('governedActions && (showsReleaseApproval(shown) || decidedHere) ? (');
    expect(tabSrc).not.toMatch(/from '[^']*\/actions\//);
    // The evidence is read again after a decision without clearing what is on screen.
    expect(tabSrc).toContain('{ keepPreviousOnReload: true },');
    expect(tabSrc).toContain('if (loading && !runs) {');
    expect(tabSrc).toContain('setDecidedFor(agentId);');
    // What a decision did belongs to the agent it was taken for.
    expect(tabSrc).toContain('const decidedHere = decidedFor === agentId;');
    expect(tabSrc).toContain('key={agentId}');
  });

  it('keeps what a decision made here did on screen when the evidence cannot be read again afterwards', () => {
    // The panel is the first part of the view where the read failed too, so it is not built anew
    // and what it holds of the decision is still said, above the failure.
    expect(tabSrc).toContain('return decidedHere ? (');
    expect(tabSrc.match(/<div className="space-y-4">\n\s+\{(?:release|approval\(NOTHING_READ\))\}\n/g)).toHaveLength(2);
    expect(tabSrc).toContain('const release = approval(runs);');
    // The answer that stands in for the evidence holds nothing: no approval, no state, no decision.
    expect(showsReleaseApproval(NOTHING_READ)).toBe(false);
    expect(pendingApproval(NOTHING_READ)).toBeNull();
    expect(stateNote(NOTHING_READ)).toBeNull();
    expect(releaseHistoryRows(NOTHING_READ.release_decisions)).toEqual([]);
    // Twin: without a decision sent from here, a read that failed shows the failure alone, as before.
    expect(tabSrc).toContain('    ) : (\n      unread\n    );');
    expect(tabSrc).toContain('<ObsEmptyCard title="Couldn\'t load release evidence" body={error ?? \'No data was returned.\'} tone="amber" />');
  });

  it('never leaves a release approval out because the API listed no run', () => {
    const noRuns = { runs: [], current_run: null, warnings: ['No pipeline name is configured for this agent’s cell.'] };
    // As before: an agent with no pipeline reads the API's sentence in place of the view.
    expect(explainsNoEvidence(noRuns, false)).toBe(true);
    // With something of a release approval to show, the view is drawn, with the panel first.
    expect(explainsNoEvidence(noRuns, true)).toBe(false);
    // Twins: without a sentence, or with a run, the view is the usual one either way.
    expect(explainsNoEvidence({ ...noRuns, warnings: [] }, false)).toBe(false);
    expect(explainsNoEvidence({ ...noRuns, warnings: undefined }, false)).toBe(false);
    const run = { run_id: EXECUTION } as EvalRuns['runs'][number];
    expect(explainsNoEvidence({ ...noRuns, runs: [run] }, false)).toBe(false);
    expect(explainsNoEvidence({ ...noRuns, current_run: run }, false)).toBe(false);
    expect(tabSrc).toContain('if (explainsNoEvidence(runs, release !== null)) {');
  });
});

describe('who is offered the decision', () => {
  const user = { can_approve_release: true };

  it('offers Approve and Reject where the API says both are open to the caller', () => {
    expect(offeredRelease({ features: ON, user, runs: runs() })).toEqual({ decide: true, approve: true, reject: true, attest: false, note: null, approveNote: null });
  });

  it('takes the API’s word for this release over the profile’s, both ways', () => {
    // The profile says the role may decide; the API says that this release is not open to this person.
    const refused = runs({}, { can_approve: false, can_reject: false, reject_refusal: 'a release decision needs the tenant of the agent’s cell (REL-01-N)', approve_refusal: 'a release decision needs the tenant of the agent’s cell (REL-01-N)' });
    expect(offeredRelease({ features: ON, user, runs: refused })).toMatchObject({
      decide: false,
      note: 'No decision on this release is open to you: a release decision needs the tenant of the agent’s cell (REL-01-N).',
    });
    // The twin: the API says the decision is open, whatever the profile carries.
    expect(offeredRelease({ features: ON, user: {}, runs: runs() }).decide).toBe(true);
  });

  it('falls back on the profile only when the answer carries neither boolean', () => {
    const silent = runs({ release_approval: { state: 'waiting' } });
    expect(offeredRelease({ features: ON, user, runs: silent })).toMatchObject({ decide: true, approve: true, reject: true });
    expect(offeredRelease({ features: ON, user: { can_approve_release: false }, runs: silent })).toMatchObject({ decide: false, note: NO_AUTHORITY_NOTE });
    for (const value of ['true', 1, null, undefined]) {
      expect(offeredRelease({ features: ON, user: { can_approve_release: value }, runs: silent }).decide).toBe(false);
    }
    expect(NO_AUTHORITY_NOTE).toContain(WHO_DECIDES_RELEASE);
    expect(WHO_DECIDES_RELEASE).toBe('A release is decided by the approver, the platform or the security role, by a person who holds the tenant of every cell that uses the pipeline.');
  });

  it('keeps Reject open and shows why Approve is not, in the API’s words: the two-person rule', () => {
    const proposer = runs({}, { can_approve: false, approve_refusal: 'the proposer of a change that was approved for this Workstream in the last 30 days cannot approve its release; another person approves, and the proposer may still reject (REL-03-N)' });
    expect(offeredRelease({ features: ON, user, runs: proposer })).toEqual({
      decide: true,
      approve: false,
      reject: true,
      attest: false,
      note: null,
      approveNote:
        'Approving is not open to you: the proposer of a change that was approved for this Workstream in the last 30 days cannot approve its release; another person approves, and the proposer may still reject (REL-03-N).',
    });
    // The twin: another person, to whom both are open, is told nothing of the kind.
    expect(offeredRelease({ features: ON, user, runs: runs() }).approveNote).toBeNull();
    // Without a sentence of the API the page still says that only rejecting is open.
    expect(offeredRelease({ features: ON, user, runs: runs({}, { can_approve: false }) }).approveNote).toBe('Approving is not open to you. Rejecting is.');
  });

  it('shows why Approve is not open when the evaluation gate of the execution did not succeed', () => {
    const failed = runs({}, { can_approve: false, approve_refusal: 'the evaluation gate of this execution is Failed; an approval needs it to have succeeded (REL-04-N)' });
    const offered = offeredRelease({ features: ON, user, runs: failed });
    expect(offered).toMatchObject({ decide: true, approve: false, reject: true });
    expect(offered.approveNote).toContain('the evaluation gate of this execution is Failed');
  });

  it('asks for the attestation exactly where the API says an approval needs it', () => {
    expect(offeredRelease({ features: ON, user, runs: runs({}, { attestation_required: true }) }).attest).toBe(true);
    expect(offeredRelease({ features: ON, user, runs: runs() }).attest).toBe(false);
    // Not where approving is not open: a rejection needs none.
    expect(offeredRelease({ features: ON, user, runs: runs({}, { attestation_required: true, can_approve: false }) }).attest).toBe(false);
    expect(ATTEST_HINT).toContain('This pipeline has no evaluation gate');
    expect(ATTEST_MISSING).toBe('Tick the statement above to approve: this pipeline has no evaluation gate.');
  });

  it('offers nothing where the portal’s configuration does not switch release approval on, and says so', () => {
    for (const features of [{ governedActions: true }, { governedActions: false, releaseApproval: true }, {}, null]) {
      expect(offeredRelease({ features, user, runs: runs() })).toMatchObject({ decide: false, approve: false, reject: false, note: NOT_ENABLED_NOTE });
    }
    expect(NOT_ENABLED_NOTE).toContain('The approval can be answered in AWS CodePipeline.');
  });

  it('offers nothing when the decision could not be addressed or could not name its evidence', () => {
    const noCell = runs({ pending_approval: { execution_id: EXECUTION, stage: 'Prod', action: 'ProdApproval' } });
    expect(offeredRelease({ features: ON, user, runs: noCell })).toMatchObject({ decide: false, note: NO_CELL_NOTE });
    for (const evidence of [null, { ...EVIDENCE, evidence_sha256: '' }, { ...EVIDENCE, evidence_sha256: 'not a hash' }]) {
      expect(offeredRelease({ features: ON, user, runs: runs({ release_evidence: evidence }) })).toMatchObject({ decide: false, note: NO_EVIDENCE_NOTE });
    }
  });

  it('does not offer a second decision on the execution a decision was just sent for', () => {
    expect(offeredRelease({ features: ON, user, runs: runs(), decidedExecution: EXECUTION })).toMatchObject({ decide: false, note: JUST_DECIDED_NOTE });
    // Another execution that waits by now is offered as usual.
    expect(offeredRelease({ features: ON, user, runs: runs(), decidedExecution: '99999999-2222-4333-8444-555555555555' }).decide).toBe(true);
  });

  it('offers nothing when nothing waits', () => {
    for (const state of ['none', 'not_readable', 'not_decidable', 'not_active']) {
      expect(offeredRelease({ features: ON, user, runs: runs({ pending_approval: null, release_evidence: null }, { state, can_approve: true, can_reject: true }) }).decide).toBe(false);
    }
    expect(offeredRelease({ features: ON, user, runs: NOTHING })).toEqual({ decide: false, approve: false, reject: false, attest: false, note: null, approveNote: null });
  });
});

describe('the request of a decision', () => {
  it('addresses the cell of the approval: its agent id in the path, its tenant and environment in the body', () => {
    expect(releaseAddress(runs().pending_approval)).toEqual({ agentId: 'orders-assistant', tenantId: 'ws1', environment: 'prod' });
    expect(releaseRequest('reject', runs(), `  ${REASON}  `, false)).toEqual({
      agentId: 'orders-assistant',
      body: { tenant_id: 'ws1', environment: 'prod', execution_id: EXECUTION, reason: REASON, evidence_sha256: SHA },
    });
    // Never the agent's own id of the inventory, which the evidence carries too.
    expect(releaseRequest('approve', runs(), REASON, false)?.agentId).not.toBe(EVIDENCE.agent_id);
  });

  it('sends the attestation only when it was given, and only with an approval', () => {
    expect(releaseRequest('approve', runs(), REASON, true)?.body).toEqual({ tenant_id: 'ws1', environment: 'prod', execution_id: EXECUTION, reason: REASON, evidence_sha256: SHA, evidence_attested: true });
    expect(releaseRequest('approve', runs(), REASON, false)?.body).not.toHaveProperty('evidence_attested');
    expect(releaseRequest('reject', runs(), REASON, true)?.body).not.toHaveProperty('evidence_attested');
  });

  it('builds no request without a cell, an execution, the evidence reference or a reason the API would accept', () => {
    expect(releaseRequest('approve', runs({ pending_approval: null }), REASON, false)).toBeNull();
    expect(releaseRequest('approve', runs({ pending_approval: { execution_id: EXECUTION, cell: { ...CELL, tenant_id: '' } } }), REASON, false)).toBeNull();
    expect(releaseRequest('approve', runs({ release_evidence: { ...EVIDENCE, evidence_sha256: 'abc' } }), REASON, false)).toBeNull();
    expect(releaseRequest('approve', runs(), 'short', false)).toBeNull();
    expect(releaseRequest('approve', runs(), 'x'.repeat(501), false)).toBeNull();
    expect(releaseAddress(null)).toBeNull();
    expect(releaseAddress({ cell: null })).toBeNull();
  });
});

describe('the evidence beside the decision', () => {
  const lines = (evidence: ReleaseEvidence, key: string) => evidenceRows(evidence).find((row) => row.key === key);

  it('words every fact of the evidence, in a fixed order', () => {
    const rows = evidenceRows(EVIDENCE);
    expect(rows.map((row) => row.key)).toEqual(['agent', 'source', 'evaluation_gate', 'registration', 'risk', 'contained', 'approved_proposals', 'not_included']);
    expect(rows.map((row) => row.label)).toEqual([
      'Agent',
      'Source revision',
      'Evaluation gate',
      'Registration',
      'Risk level',
      'Containment',
      'Changes approved for this Workstream in the last 30 days',
      'Not in this evidence',
    ]);
    expect(lines(EVIDENCE, 'agent')?.lines).toEqual(['orders-assistant', 'Workstream cell ws1/orders-assistant (prod)']);
    expect(lines(EVIDENCE, 'source')?.lines).toEqual(['a1b2c3d4', 'Add the returns tool']);
    expect(lines(EVIDENCE, 'evaluation_gate')).toMatchObject({ lines: ['Succeeded', 'All checks passed'], attention: false });
    expect(lines(EVIDENCE, 'registration')).toMatchObject({ lines: ['Approved', 'Review due by 2027-05-01', 'Last reviewed 2026-11-01'], attention: false });
    expect(lines(EVIDENCE, 'risk')).toMatchObject({ lines: ['Low'], attention: false });
    expect(lines(EVIDENCE, 'contained')).toMatchObject({ lines: ['Not contained'], attention: false });
    expect(lines(EVIDENCE, 'approved_proposals')?.lines).toEqual(['Proposal p-0001, approved 2026-11-20']);
    expect(lines(EVIDENCE, 'not_included')?.lines).toEqual(EVIDENCE.not_included);
  });

  it('says what the evaluation gate did, and never reads a gate that did not succeed as one that did', () => {
    const gate = (evaluation_gate: ReleaseEvidence['evaluation_gate']) => lines({ ...EVIDENCE, evaluation_gate }, 'evaluation_gate');
    expect(gate({ in_pipeline: false })).toMatchObject({ lines: ['This pipeline has no evaluation gate. An approval then needs a statement that the evidence was reviewed.'], attention: true });
    expect(gate({ in_pipeline: true, read: false })).toMatchObject({ lines: ['The runs of the gate in this execution could not be read, so its result is not known.'], attention: true });
    expect(gate({ in_pipeline: true, read: true, status: null })).toMatchObject({ lines: ['It did not run in this execution.'], attention: true });
    expect(gate({ in_pipeline: true, status: 'Failed', summary: '2 checks failed' })).toMatchObject({ lines: ['Failed', '2 checks failed'], attention: true });
    expect(gate({ in_pipeline: true, status: 'InProgress' })).toMatchObject({ lines: ['InProgress'], attention: true });
    expect(gate(null)).toMatchObject({ lines: [NOT_KNOWN], attention: true });
  });

  it('never shows approved changes that could not be read as none', () => {
    expect(lines({ ...EVIDENCE, proposals_read: false, approved_proposals: [] }, 'approved_proposals')).toMatchObject({
      lines: ['Could not be read, so it is not known whether a change was approved.'],
      attention: true,
    });
    // The twin: a list that was read and is empty is none.
    expect(lines({ ...EVIDENCE, approved_proposals: [] }, 'approved_proposals')).toMatchObject({ lines: ['None'], attention: false });
    expect(lines({ ...EVIDENCE, proposals_window_days: null }, 'approved_proposals')?.label).toBe('Changes approved for this Workstream');
  });

  it('says what is not known in words, and marks what speaks against an approval', () => {
    expect(lines({ ...EVIDENCE, contained: null }, 'contained')).toMatchObject({ lines: [NOT_KNOWN], attention: true });
    expect(lines({ ...EVIDENCE, contained: true }, 'contained')).toMatchObject({ lines: ['Contained: invocations of the agent are denied.'], attention: true });
    expect(lines({ ...EVIDENCE, source_revision: null, source_summary: null }, 'source')).toMatchObject({
      lines: ['Not known: the execution is not among the newest executions the portal lists.'],
      attention: true,
    });
    expect(lines({ ...EVIDENCE, risk_level: 'critical', risk_reasons: ['RUNTIME_PUBLIC', 'REVIEW_OVERDUE'] }, 'risk')).toMatchObject({
      lines: ['Critical', 'Reasons: RUNTIME_PUBLIC, REVIEW_OVERDUE'],
      attention: true,
    });
    expect(lines({ ...EVIDENCE, registration: { registered: false } }, 'registration')).toMatchObject({ lines: ['This agent has no registration.'], attention: true });
    expect(lines({ ...EVIDENCE, registration: { registered: true, status: 'DEPRECATED', review_by: null, last_reviewed_at: null } }, 'registration')).toMatchObject({
      lines: ['Retired', 'No review date', 'Not reviewed yet'],
      attention: true,
    });
  });

  it('shows a fact it has no wording for under its own name, so that nothing the API sent is left out', () => {
    const more = evidenceRows({ ...EVIDENCE, change_ticket: 'CHG-1042', gates: { smoke: true, load: null }, tags: [], evidence_sha256: SHA });
    expect(more.slice(-3)).toEqual([
      { key: 'fact:change_ticket', label: 'Change ticket', lines: ['CHG-1042'] },
      { key: 'fact:gates', label: 'Gates', lines: ['smoke Yes; load Not known'] },
      { key: 'fact:tags', label: 'Tags', lines: ['None'] },
    ]);
    // The evidence reference is not a row: it stands on a line of its own.
    expect(more.some((row) => row.key.includes('evidence_sha256'))).toBe(false);
    expect(factLabel('evaluationGateStatus')).toBe('Evaluation gate status');
    expect(evidenceRows(null)).toEqual([]);
  });

  it('shows no account id in full', () => {
    const arn = `arn:aws:codepipeline:eu-west-1:${'1'.repeat(12)}:ws1-orders-workload`;
    const rows = evidenceRows({ ...EVIDENCE, source_summary: `Deployed from ${arn}`, origin: arn });
    expect(JSON.stringify(rows)).not.toContain('1'.repeat(12));
  });
});

describe('what is said before and after a decision', () => {
  it('says what each decision does, and that an unanswered approval fails too', () => {
    expect(DECISION_EFFECTS).toHaveLength(3);
    expect(DECISION_EFFECTS[0]).toContain('The pipeline deploys; the portal only hands over the decision.');
    expect(DECISION_EFFECTS[1]).toContain('nothing of it is deployed to production');
    expect(DECISION_EFFECTS[2]).toContain('seven days, unless the pipeline sets another');
  });

  it('states the two-person rule beside every decision, and whose name the pipeline keeps', () => {
    expect(TWO_PERSON_NOTE).toContain('whoever proposed a change that was approved for this Workstream in the last 30 days cannot approve the release');
    expect(TWO_PERSON_NOTE).toContain('Rejecting is open to everyone who may decide.');
    expect(RECORD_NOTE).toContain('names that function’s role');
    expect(RECORD_NOTE).toContain('not your name');
    expect(RECORD_NOTE).toContain('audit trail under the same reference');
    expect(panelSrc).toContain('{TWO_PERSON_NOTE}');
    expect(panelSrc).toContain('{RECORD_NOTE}');
  });

  it('claims the hand-over only for an answer that says the pipeline took the decision', () => {
    expect(releaseMessage('approve', { outcome: 'allowed' })).toEqual({ tone: 'done', text: 'The approval was handed to the pipeline. The execution goes on with what follows the approval in the production stage.' });
    expect(releaseMessage('reject', { outcome: 'allowed' })).toEqual({
      tone: 'done',
      text: 'The rejection was handed to the pipeline. The execution fails at the approval, and nothing of it is deployed to production.',
    });
    expect(releaseMessage('approve', {}).tone).toBe('done');
    // Any other word is shown as recorded, and nothing is claimed.
    expect(releaseMessage('approve', { outcome: 'unknown' })).toEqual({
      tone: 'unsure',
      text: 'The decision was sent, and the API answered with the outcome “unknown”. Read the evidence again to see whether the approval still waits.',
    });
  });

  it('shows a failure with the way to read the evidence again, and words that way for a release', () => {
    expect(panelSrc).toContain('refreshHint="Read the evidence again to see what waits now."');
    expect(panelSrc).toContain("{failure && failure.kind !== 'conflict' && (");
    expect(REFRESH_HINT).toBe('Refresh to see the record’s current state.');
  });

  it('sends a decision through the release client only, addressed as the view rules say', () => {
    expect(panelSrc).toContain('releaseApi.approve(request.agentId, request.body) : releaseApi.reject(request.agentId, request.body)');
    expect(panelSrc).not.toMatch(/client\.(post|put|delete)|fetch\(/);
    // The attestation is asked for before an approval is sent, never after.
    expect(panelSrc).toContain("const unattested = decision === 'approve' && offered.attest && !attested;");
    expect(panelSrc).toContain('if (problem || unattested) return;');
  });
});

describe('the decisions taken so far', () => {
  const event = (over: Partial<ReleaseDecisionEvent>): ReleaseDecisionEvent => ({
    event_id: 'e1',
    request_id: 'r1',
    at: '2026-11-29T10:00:00Z',
    phase: 'result',
    action: 'release_approve',
    outcome: 'allowed',
    reason: REASON,
    actor_label: 'lee@example.com',
    actor_role: 'approver',
    status_after: 'Approved',
    execution_id: EXECUTION,
    ...over,
  });

  it('lists one row per decision: the result, a refusal, or an intent whose result never arrived', () => {
    const rows = releaseHistoryRows([
      event({ event_id: 'e5', request_id: 'r4', phase: 'intent', status_after: null }),
      event({ event_id: 'e4', request_id: 'r3', action: 'release_approve', outcome: 'denied', reason: 'the proposer cannot approve (REL-03-N)', status_after: null }),
      event({ event_id: 'e3', request_id: 'r2', action: 'release_reject', outcome: 'failed', status_after: 'unknown' }),
      event({ event_id: 'e2', request_id: 'r1' }),
      event({ event_id: 'e1', request_id: 'r1', phase: 'intent', status_after: null }),
    ]);
    expect(rows.map((row) => [row.key, row.action, row.outcome, row.told])).toEqual([
      ['e5', 'release_approve', 'incomplete', ''],
      ['e4', 'release_approve', 'denied', ''],
      ['e3', 'release_reject', 'failed', NOT_CONFIRMED],
      ['e2', 'release_approve', 'allowed', 'Approved'],
    ]);
    expect(rows[3]).toMatchObject({ actor: 'lee@example.com', role: 'approver', execution: EXECUTION, reason: REASON });
    expect(releaseHistoryRows(null)).toEqual([]);
    expect(releaseActionLabel('release_approve')).toBe('Approve release');
    expect(releaseActionLabel('release_reject')).toBe('Reject release');
    expect(releaseActionLabel('release')).toBe('release');
  });
});

describe('the panel as it is drawn', () => {
  /** The panel's markup for an answer of the API. The profile is not read here: the answer says what the caller may do. */
  function drawn(answer: EvalRuns, features: PortalFeatures = ON): string {
    return renderToStaticMarkup(
      createElement(UserProvider, null, createElement(FeaturesProvider, { value: features }, createElement(ReleaseApprovalPanel, { runs: answer, onDecided: () => undefined }))),
    );
  }
  const textOf = (markup: string) =>
    markup
      .replace(/<[^>]+>/g, ' ')
      .replace(/&#x27;/g, "'")
      .replace(/&quot;/g, '"')
      .replace(/&amp;/g, '&')
      .replace(/\s+/g, ' ')
      .replace(/ ([.,:;])/g, '$1')
      .trim();
  const buttons = (markup: string) => [...markup.matchAll(/<button\b([^>]*)>([^<]*)<\/button>/g)].map((m) => `${m[2]}${/\sdisabled=""/.test(m[1]) ? ' (disabled)' : ''}`);

  it('shows what waits, the evidence, the decision and the two notes, when both decisions are open', () => {
    const markup = drawn(runs());
    const page = textOf(markup);
    expect(page.startsWith('Waiting for approval ProdGatewayApproval in stage Prod of ws1-orders-workload waits for an answer, since ')).toBe(true);
    expect(page).toContain(`Execution ${EXECUTION}.`);
    for (const label of ['Evidence for this decision', 'Source revision', 'Evaluation gate', 'Registration', 'Risk level', 'Containment', 'Not in this evidence']) {
      expect(page).toContain(label);
    }
    expect(page).toContain(`Evidence reference: ${SHA.slice(0, 12)}.`);
    expect(buttons(markup)).toEqual(['Approve release', 'Reject release']);
    expect(markup).not.toContain('type="checkbox"');
    // Who may decide, the two-person rule and whose name the pipeline keeps are said to everyone who is shown the approval.
    expect(page).toContain(WHO_DECIDES_RELEASE);
    expect(page).toContain(TWO_PERSON_NOTE);
    expect(page).toContain(RECORD_NOTE);
    // The approval token of the pipeline is nowhere in what is drawn, and neither is a full hash.
    expect(markup).not.toContain(SHA);
  });

  it('draws Approve disabled with the API’s reason beside it when only rejecting is open: the two-person rule', () => {
    const refusal = 'the proposer of a change that was approved for this Workstream in the last 30 days cannot approve its release; another person approves, and the proposer may still reject (REL-03-N)';
    const markup = drawn(runs({}, { can_approve: false, approve_refusal: refusal }));
    expect(buttons(markup)).toEqual(['Approve release (disabled)', 'Reject release']);
    expect(markup).toContain('aria-describedby="release-approve-unavailable"');
    expect(textOf(markup)).toContain(`Approving is not open to you: ${refusal}.`);
  });

  it('asks for the attestation only where the API says an approval needs it', () => {
    const markup = drawn(runs({}, { attestation_required: true }));
    expect(markup.match(/type="checkbox"/g)).toHaveLength(1);
    expect(textOf(markup)).toContain('I have reviewed the evidence above and state so, in place of an evaluation gate.');
    expect(textOf(markup)).toContain(ATTEST_HINT);
  });

  it('offers no decision to a caller the API refuses, or in a portal whose configuration does not switch it on, and says why', () => {
    const refused = drawn(runs({}, { can_approve: false, can_reject: false, reject_refusal: 'a release decision requires the approver, security or platform role; principal holds \'developer\' (REL-01-N)' }));
    expect(buttons(refused)).toEqual([]);
    expect(textOf(refused)).toContain("No decision on this release is open to you: a release decision requires the approver, security or platform role; principal holds 'developer' (REL-01-N).");
    // The evidence is still shown to everyone who reads the agent, and so is who may decide.
    expect(textOf(refused)).toContain('Evidence for this decision');
    expect(textOf(refused)).toContain(WHO_DECIDES_RELEASE);
    const off = drawn(runs(), { governedActions: true });
    expect(buttons(off)).toEqual([]);
    expect(textOf(off)).toContain(NOT_ENABLED_NOTE);
  });

  it('says in words that nothing waits, or that the state could not be read, and offers nothing', () => {
    const none = drawn(runs({ pending_approval: null, release_evidence: null }, { state: 'none', can_approve: false, can_reject: false }));
    expect(textOf(none)).toBe('Release approval No approval waits. No production approval of this agent’s pipeline waits for a decision.');
    expect(buttons(none)).toEqual([]);
    const unread = drawn(runs({ pending_approval: null, release_evidence: null }, { state: 'not_readable', error_code: 'AccessDeniedException' }));
    expect(textOf(unread)).toBe('Release approval Not readable. Whether a production approval of this agent’s pipeline waits could not be read. AccessDeniedException.');
    expect(textOf(unread)).not.toContain('No approval waits');
  });

  it('lists the decisions taken before, refusals included, also when nothing waits', () => {
    const decisions: ReleaseDecisionEvent[] = [
      { event_id: 'e2', request_id: 'r2', at: '2026-11-29T11:00:00Z', phase: 'result', action: 'release_approve', outcome: 'denied', reason: 'the proposer cannot approve (REL-03-N)', actor_label: 'dana@example.com', actor_role: 'security', execution_id: EXECUTION },
      { event_id: 'e1', request_id: 'r1', at: '2026-11-29T10:00:00Z', phase: 'result', action: 'release_reject', outcome: 'allowed', reason: REASON, actor_label: 'lee@example.com', actor_role: 'approver', status_after: 'Rejected', execution_id: EXECUTION },
    ];
    const page = textOf(drawn(runs({ pending_approval: null, release_evidence: null, release_decisions: decisions, release_decisions_truncated: true }, { state: 'none' })));
    expect(page).toContain('Release decisions taken through the portal');
    expect(page).toContain('dana@example.com security Approve release Denied');
    expect(page).toContain('lee@example.com approver Reject release Pipeline told: Rejected Allowed');
    expect(page).toContain('Only decisions taken through the portal are listed. An approval that was answered in the AWS CodePipeline console is not in this history.');
    expect(page).toContain('Only the newest entries are listed. Older entries exist and are not shown here.');
  });

  it('draws nothing at all when there is nothing of a release approval to say', () => {
    expect(drawn(NOTHING)).toBe('');
    expect(drawn(runs({ pending_approval: null, release_evidence: null }, { state: 'not_active', detail: 'Release approval is not switched on in this deployment.' }))).toBe('');
  });
});
