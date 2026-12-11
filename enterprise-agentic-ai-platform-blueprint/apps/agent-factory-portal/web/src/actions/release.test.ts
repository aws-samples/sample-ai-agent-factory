// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, describe, expect, it, vi } from 'vitest';
import client, { ApiRequestError } from '../api/client';
import type { EvalRuns, PendingApproval, ReleaseApproval, ReleaseDecisionEvent, ReleaseEvidence } from '../api/client';
import { FIREWALL_BLOCKED_MESSAGE, GATEWAY_FORBIDDEN_MESSAGE } from '../api/gatewayErrors';
import tabSrc from '../components/governance/agent-tabs/EvaluationsTab.tsx?raw';
import { NOTHING_READ, explainsNoEvidence, showsReleaseApproval } from '../components/governance/agent-tabs/evaluationsLogic';
import { FeaturesProvider, type PortalFeatures } from '../config/features';
import { UserProvider } from '../contexts/UserContext';
import { REFRESH_HINT } from './ActionFailurePanel';
import { REFUSED_TITLE, refusalRule } from './decisionRules';
import ReleaseApprovalPanel from './ReleaseApprovalPanel';
import panelSrc from './ReleaseApprovalPanel.tsx?raw';
import { CONFLICT_TITLE, FORBIDDEN_TITLE } from './registrationsClient';
import {
  RELEASE_CHANGED_TITLE,
  RELEASE_NOT_CONFIRMED_TITLE,
  RELEASE_NOT_FOUND_TITLE,
  classifyReleaseFailure,
  releaseApi,
  rereadsEvidence,
} from './releaseClient';
import {
  ATTEST_HINT,
  ATTEST_MISSING,
  DECISION_EFFECTS,
  DEPLOYED_BEFORE_LEAD,
  JUST_DECIDED_NOTE,
  NOTHING_DEPLOYED_BEFORE,
  NOT_CONFIRMED,
  NOT_DECIDED,
  NOT_TAKEN,
  NO_ENTRY,
  READING_AGAIN_NOTE,
  NOT_ENABLED_NOTE,
  NOT_ENABLED_RECEIPT_NOTE,
  NOT_KNOWN,
  NO_AUTHORITY_NOTE,
  NO_CELL_NOTE,
  NO_EVIDENCE_NOTE,
  PAUSED_ANSWERED_ONE,
  PAUSED_ANSWERED_SEVERAL,
  PAUSED_AT_ONE,
  PAUSED_AT_SEVERAL,
  PAUSED_SEVERAL_HEADING,
  PAUSED_STEPS_SHOWN,
  RECEIPT_REJECTION_NOTE,
  RECEIPT_RULE,
  RECORD_NOTE,
  TWO_PERSON_NOTE,
  WAITING_SINCE_NOT_KNOWN,
  WAITING_UNNAMED_NOTE,
  WHO_DECIDES_RELEASE,
  JUST_DECIDED_HOLD_MS,
  afterHold,
  afterRead,
  approvalName,
  awaitsSentDecision,
  beforeApproval,
  enteredFor,
  evidenceKey,
  evidenceRows,
  factLabel,
  offeredRelease,
  pausedMore,
  pausedMoreLine,
  pausedSteps,
  pendingApproval,
  releaseActionLabel,
  releaseAddress,
  releaseEnabled,
  releaseHistoryRows,
  releaseMessage,
  releaseRequest,
  releaseState,
  stateNote,
  waitingSince,
  withAttestation,
  withReason,
  type SentDecision,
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

  /** A 403 as the API client hands it to a page. */
  const refused = (detail: string) => new ApiRequestError(detail, 403, detail, { detail, action: 'release_approve', request_id: 'req-9' });

  it('heads a 403 as a matter of authority only where the rule is about who asks (W5R-05)', () => {
    const role = "a release decision requires the approver, security or platform role; principal holds 'developer' (REL-01-N)";
    const proposer = 'the proposer of a change that was approved for this Workstream in the last 30 days cannot approve its release; another person approves, and the proposer may still reject (REL-03-N)';
    for (const detail of [role, proposer]) {
      expect(classifyReleaseFailure(refused(detail), 'The release could not be approved')).toMatchObject({ kind: 'forbidden', title: FORBIDDEN_TITLE, message: detail, requestId: 'req-9' });
    }
    // The evaluation gate and the missing statement are about the release, not about the person: who holds the authority is not told that they do not.
    const gate = 'the evaluation gate of this execution is Failed; an approval needs it to have succeeded (REL-04-N)';
    const attest = 'this pipeline has no evaluation gate, so an approval needs evidence_attested: the person states that the evidence was reviewed (REL-04-N)';
    for (const detail of [gate, attest]) {
      const failure = classifyReleaseFailure(refused(detail), 'The release could not be approved');
      expect(failure).toMatchObject({ kind: 'forbidden', title: REFUSED_TITLE, message: detail, requestId: 'req-9' });
      expect(failure.title).not.toBe(FORBIDDEN_TITLE);
    }
    expect(REFUSED_TITLE).toBe('The API refused this request');
    // A sentence of the API that names no rule this page knows is not read as one about authority either.
    expect(classifyReleaseFailure(refused('No portal role is mapped to your groups.'), 'fallback').title).toBe(REFUSED_TITLE);
    expect(refusalRule(gate)).toBe('REL-04');
    expect(refusalRule(role)).toBe('REL-01');
    expect(refusalRule('Agent not found')).toBeNull();
  });

  it('heads a 403 the API did not send (the gateway, the firewall) with the action’s own heading (W5R-05)', () => {
    // Neither says anything of the person's authority: nothing reached the function that decides it.
    const gateway = classifyReleaseFailure(new ApiRequestError(GATEWAY_FORBIDDEN_MESSAGE, 403, undefined, { message: 'Forbidden' }), 'The release could not be rejected');
    expect(gateway).toMatchObject({ kind: 'forbidden', title: 'The release could not be rejected', message: GATEWAY_FORBIDDEN_MESSAGE });
    const firewall = classifyReleaseFailure(new ApiRequestError(FIREWALL_BLOCKED_MESSAGE, 403, undefined, '<html>blocked</html>'), 'The release could not be approved');
    expect(firewall).toMatchObject({ kind: 'forbidden', title: 'The release could not be approved', message: FIREWALL_BLOCKED_MESSAGE });
  });

  it('reads the evidence again at once after an answer that says, or may mean, that what waits is no longer what was shown (W5R-02)', () => {
    const said = (status: number, detail: string) => new ApiRequestError(detail, status, detail, { detail });
    expect(rereadsEvidence(said(409, 'the production approval that waits is for another execution than the one that was reviewed (REL-02-N)'))).toBe(true);
    expect(rereadsEvidence(said(403, 'the evaluation gate of this execution is Failed (REL-04-N)'))).toBe(true);
    expect(rereadsEvidence(said(404, 'Agent not found'))).toBe(true);
    expect(rereadsEvidence(said(502, 'It is not known whether the pipeline received the decision (InternalFailure).'))).toBe(true);
    // Twins: an answer that says nothing of the release leaves the evidence on screen, with the way to read it again.
    expect(rereadsEvidence(said(503, 'The audit trail could not be written'))).toBe(false);
    expect(rereadsEvidence(said(422, 'reason: String should have at least 10 characters'))).toBe(false);
    expect(rereadsEvidence(said(429, 'Too many requests'))).toBe(false);
    expect(rereadsEvidence(new ApiRequestError(GATEWAY_FORBIDDEN_MESSAGE, 403, undefined, { message: 'Forbidden' }))).toBe(false);
    expect(rereadsEvidence(new ApiRequestError('Not Found', 404, undefined, { message: 'Not Found' }))).toBe(false);
    expect(rereadsEvidence(new Error('offline'))).toBe(false);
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

  it('reads the seven states of the API, and takes no word it does not know for one of them', () => {
    expect(releaseState(runs())).toBe('waiting');
    for (const state of ['none', 'not_readable', 'not_decidable', 'paused_elsewhere', 'not_active', 'no_pipeline'] as const) {
      expect(releaseState(runs({ pending_approval: null, release_evidence: null }, { state }))).toBe(state);
    }
    // A word that only looks like one of them is not one of them.
    for (const state of ['paused', 'paused_somewhere', 'paused-elsewhere', 'pausedelsewhere']) {
      expect(releaseState(runs({ pending_approval: null }, { state }))).toBe('unknown');
    }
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

describe('a pipeline that is paused at a step the portal does not decide', () => {
  const HAND_OFF = { stage: 'RegistryRoles', action: 'GatewayPermissionReady', execution_id: EXECUTION, since: null };
  const REVIEW = { stage: 'Prod', action: 'AgenticAI-ws1-orders-prod-ToolGateway.ProdToolGatewayPlanReview', execution_id: EXECUTION, since: null };
  const DETAIL =
    'The pipeline is paused at the manual approval GatewayPermissionReady in stage RegistryRoles. That step is not the production approval: it is answered in the pipeline, in AWS CodePipeline, and not in the portal. No production approval waits.';
  /** An answer of the API in that state. Nothing waits to be decided, so it carries no approval and no evidence. */
  const paused = (approval: Partial<ReleaseApproval> = {}) =>
    runs({ pending_approval: null, release_evidence: null }, { state: 'paused_elsewhere', can_approve: false, can_reject: false, detail: DETAIL, paused_at: [HAND_OFF], paused_more: 0, ...approval });

  it('says that the pipeline is paused, at which stage and step, and that the step is answered in the pipeline and not in the portal', () => {
    expect(stateNote(paused())).toEqual({
      heading: 'The pipeline is paused at a step the portal does not decide',
      body: 'This agent’s pipeline waits at a manual approval that is not its production approval:',
      steps: [{ name: 'GatewayPermissionReady in stage RegistryRoles', execution: EXECUTION, since: null }],
      more: 0,
      after: 'This step is answered in the pipeline, in AWS CodePipeline, and not in the portal. No production approval waits, so there is nothing to decide here.',
    });
    // The step is named as the pipeline names it, whatever it is called: no name is written into the page.
    expect(stateNote(paused({ paused_at: [REVIEW] }))?.steps).toEqual([
      { name: 'AgenticAI-ws1-orders-prod-ToolGateway.ProdToolGatewayPlanReview in stage Prod', execution: EXECUTION, since: null },
    ]);
    expect(stateNote(paused({ paused_at: [{ stage: 'Checks', action: 'AnythingAtAll' }] }))?.steps).toEqual([{ name: 'AnythingAtAll in stage Checks', execution: '', since: null }]);
  });

  it('lists several steps in the order the API sends them, and counts the ones it does not list', () => {
    const hold = { stage: 'Assets', action: 'AssetsQualifiedBeforeRegistryRoles', execution_id: '99999999-2222-4333-8444-555555555555', since: null };
    const two = stateNote(paused({ paused_at: [hold, HAND_OFF] }));
    expect(two).toMatchObject({ heading: PAUSED_SEVERAL_HEADING, body: PAUSED_AT_SEVERAL, after: PAUSED_ANSWERED_SEVERAL, more: 0 });
    expect(two?.steps?.map((step) => step.name)).toEqual(['AssetsQualifiedBeforeRegistryRoles in stage Assets', 'GatewayPermissionReady in stage RegistryRoles']);
    expect(two?.steps?.map((step) => step.execution)).toEqual(['99999999-2222-4333-8444-555555555555', EXECUTION]);
    // One step listed and more counted: still several.
    expect(stateNote(paused({ paused_more: 4 }))).toMatchObject({ heading: PAUSED_SEVERAL_HEADING, body: PAUSED_AT_SEVERAL, after: PAUSED_ANSWERED_SEVERAL, more: 4 });
    expect(pausedMoreLine(4)).toBe('4 more manual approvals, which are not listed here.');
    expect(pausedMoreLine(1)).toBe('One more manual approval, which is not listed here.');
    // A count that is no count is not one: nothing is claimed to wait beyond the list.
    for (const paused_more of [null, undefined, -1, 1.5, Number.NaN, '3' as never]) expect(pausedMore(paused({ paused_more }))).toBe(0);
    // The page lists no more than the API does, and counts what it cuts.
    const many = Array.from({ length: PAUSED_STEPS_SHOWN + 2 }, (_unused, index) => ({ stage: 'Checks', action: `Review${index}` }));
    expect(pausedSteps(paused({ paused_at: many }))).toHaveLength(PAUSED_STEPS_SHOWN);
    expect(pausedMore(paused({ paused_at: many, paused_more: 3 }))).toBe(5);
    expect(PAUSED_STEPS_SHOWN).toBe(20);
  });

  it('says since when a step waits only where the API says a time', () => {
    const timed = stateNote(paused({ paused_at: [{ ...HAND_OFF, since: '2026-12-04T09:00:00Z' }] }));
    expect(timed?.steps?.[0].since).toBe('2026-12-04T09:00:00Z');
    for (const since of [null, undefined, '', 'InProgress', 1764838800 as never]) {
      expect(stateNote(paused({ paused_at: [{ ...HAND_OFF, since }] }))?.steps?.[0].since).toBeNull();
    }
  });

  it('shows the API’s own sentence where it lists no step, and the page’s where it sends neither', () => {
    for (const paused_at of [undefined, null, [], [{}], [{ stage: ' ', action: '' }], ['GatewayPermissionReady' as never], 'RegistryRoles' as never]) {
      expect(stateNote(paused({ paused_at }))).toEqual({ heading: 'The pipeline is paused at a step the portal does not decide', body: DETAIL });
    }
    expect(stateNote(paused({ paused_at: [], detail: null }))).toEqual({
      heading: 'The pipeline is paused at a step the portal does not decide',
      body: 'This agent’s pipeline is paused at a manual approval that is not its production approval. That step is answered in the pipeline, in AWS CodePipeline, and not in the portal. No production approval waits, so there is nothing to decide here.',
    });
    // An entry that names only one of the two is still a step, and is said with what it names.
    expect(pausedSteps(paused({ paused_at: [{ stage: 'RegistryRoles' }, { action: 'GatewayPermissionReady' }] })).map((step) => step.name)).toEqual([
      'A manual approval in stage RegistryRoles',
      'GatewayPermissionReady',
    ]);
  });

  it('shows no account id of a name in full, and writes its sentences in plain words', () => {
    const named = pausedSteps(paused({ paused_at: [{ stage: `Deploy-${'1'.repeat(12)}`, action: `Review-of-${'2'.repeat(12)}` }] }))[0].name;
    expect(named).not.toMatch(/\d{12}/);
    expect(named.startsWith('Review-of-')).toBe(true);
    expect(named).toContain(' in stage Deploy-');
    for (const sentence of [PAUSED_AT_ONE, PAUSED_AT_SEVERAL, PAUSED_ANSWERED_ONE, PAUSED_ANSWERED_SEVERAL, PAUSED_SEVERAL_HEADING, pausedMoreLine(2), stateNote(paused({ paused_at: [], detail: null }))?.body ?? '']) {
      expect(sentence).not.toMatch(/[\u2013\u2014]/);
      expect(sentence).not.toMatch(/token/i);
    }
  });

  it('offers no decision and builds no request, whatever the answer says the caller may do', () => {
    const user = { can_approve_release: true };
    const open = paused({ can_approve: true, can_reject: true });
    expect(offeredRelease({ features: ON, user, runs: open })).toEqual({ decide: false, approve: false, reject: false, attest: false, note: null, approveNote: null, rejectNote: null });
    expect(releaseRequest('approve', open, REASON, true)).toBeNull();
    expect(releaseRequest('reject', open, REASON, false)).toBeNull();
    expect(pendingApproval(open)).toBeNull();
    // Nothing a step names can stand in for an approval: the page has no address and no evidence to send.
    expect(releaseAddress(pendingApproval(open))).toBeNull();
    expect(evidenceKey(open)).toBeNull();
  });

  it('is drawn where the Release evidence view draws the panel, and settles a decision that was sent before the pause', () => {
    expect(showsReleaseApproval(paused())).toBe(true);
    // An approval through the portal lets the execution go on, and it then stops at a review: no production approval waits.
    const sent: SentDecision = { executionId: EXECUTION, decidedAt: '2026-11-30T03:05:00Z', sentAt: 1_764_471_900_000, settled: false };
    expect(afterRead(sent, paused())).toEqual({ ...sent, settled: true });
    // Twin: a word the page does not know settles nothing.
    expect(afterRead(sent, runs({ pending_approval: null, release_evidence: null }, { state: 'paused' }))).toBe(sent);
  });

  it('gives way to a production approval that waits: the page then shows what can be decided', () => {
    // The API sends no pause beside an approval that waits. Should an answer carry one all the same, nothing is said of it.
    const both = runs({}, { paused_at: [HAND_OFF], paused_more: 0 });
    expect(releaseState(both)).toBe('waiting');
    expect(stateNote(both)).toBeNull();
    expect(offeredRelease({ features: ON, user: { can_approve_release: true }, runs: both }).decide).toBe(true);
  });
});

describe('since when an approval waits', () => {
  it('is the time the API sends, and nothing else', () => {
    expect(waitingSince({ waiting_since: '2026-11-30T03:00:00Z' })).toBe('2026-11-30T03:00:00Z');
    expect(waitingSince({ waiting_since: ' 2026-11-30T03:00:00+00:00 ' })).toBe('2026-11-30T03:00:00+00:00');
    expect(waitingSince(runs().pending_approval)).toBe('2026-11-30T03:00:00Z');
  });

  it('is not known where the API sends null, no field, or something that is no time', () => {
    for (const value of [null, undefined, '', '   ', 'soon', 'InProgress', 1764471600, {}, []]) {
      expect(waitingSince({ waiting_since: value as never })).toBeNull();
    }
    expect(waitingSince({})).toBeNull();
    expect(waitingSince(null)).toBeNull();
    expect(waitingSince(undefined)).toBeNull();
  });

  it('is drawn by the panel through that rule, with the sentence for a time that is not known beside it', () => {
    expect(panelSrc).toContain('const since = waitingSince(pending);');
    expect(panelSrc).toContain('{WAITING_SINCE_NOT_KNOWN}');
    // The panel reads the field nowhere itself: what is no time never reaches the page as one.
    expect(panelSrc).not.toMatch(/pending\.waiting_since/);
  });
});

describe('where the Release evidence view draws the panel', () => {
  it('draws it for an approval that waits, for a state that is worth saying, and for decisions taken before', () => {
    expect(showsReleaseApproval(runs())).toBe(true);
    for (const state of ['none', 'not_readable', 'not_decidable', 'paused_elsewhere', 'paused']) {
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
    expect(offeredRelease({ features: ON, user, runs: runs() })).toEqual({ decide: true, approve: true, reject: true, attest: false, note: null, approveNote: null, rejectNote: null });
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

  // This API sends both words as booleans, and a pending approval in the state `waiting` only. The four cases
  // below are an answer that does otherwise: the page opens a decision on the boolean `true` and on nothing else.
  /** What an answer can carry in place of a boolean. */
  const NOT_A_BOOLEAN = [null, undefined, 'true', 'false', 1, 0, {}] as unknown as boolean[];
  const NOTHING_OFFERED = { decide: false, approve: false, reject: false, attest: false, note: null, approveNote: null, rejectNote: null };

  it('opens Approve on the boolean true alone, whatever the answer carries in its place', () => {
    for (const value of NOT_A_BOOLEAN) {
      const offered = offeredRelease({ features: ON, user, runs: runs({}, { can_approve: value, can_reject: true, attestation_required: true }) });
      expect(offered).toMatchObject({ decide: true, approve: false, reject: true, attest: false, approveNote: 'Approving is not open to you. Rejecting is.' });
    }
    // Twin: the boolean opens it.
    expect(offeredRelease({ features: ON, user, runs: runs({}, { can_approve: true, can_reject: true }) })).toMatchObject({ decide: true, approve: true, reject: true, approveNote: null });
  });

  it('opens Reject on the boolean true alone, whatever the answer carries in its place', () => {
    for (const value of NOT_A_BOOLEAN) {
      expect(offeredRelease({ features: ON, user, runs: runs({}, { can_approve: true, can_reject: value }) })).toMatchObject({ decide: true, approve: true, reject: false });
      // With approving refused as well, nothing is open, and the page says so.
      expect(offeredRelease({ features: ON, user, runs: runs({}, { can_approve: false, can_reject: value }) })).toEqual({ ...NOTHING_OFFERED, note: NO_AUTHORITY_NOTE });
    }
    // Twin: the boolean opens it.
    expect(offeredRelease({ features: ON, user, runs: runs({}, { can_approve: false, can_reject: true }) })).toMatchObject({ decide: true, approve: false, reject: true });
  });

  it('takes the API’s word as soon as the answer carries one of the two booleans, and the profile’s for neither decision', () => {
    // One word, and it refuses. The profile says the role may decide, and does not stand in for the word that is missing.
    for (const one of [{ can_approve: false, can_reject: undefined }, { can_approve: undefined, can_reject: false }]) {
      expect(offeredRelease({ features: ON, user, runs: runs({}, one) })).toEqual({ ...NOTHING_OFFERED, note: NO_AUTHORITY_NOTE });
    }
    // One word, and it opens. That decision is offered and the other is not, to a person whose profile says neither is.
    const mayNot = { can_approve_release: false };
    expect(offeredRelease({ features: ON, user: mayNot, runs: runs({}, { can_approve: undefined, can_reject: true }) })).toMatchObject({ decide: true, approve: false, reject: true });
    expect(offeredRelease({ features: ON, user: mayNot, runs: runs({}, { can_approve: true, can_reject: undefined }) })).toMatchObject({ decide: true, approve: true, reject: false });
  });

  it('offers nothing in a state other than waiting, even beside a pending approval and both words', () => {
    for (const state of ['paused_elsewhere', 'not_decidable', 'none', 'not_readable', 'not_active', 'no_pipeline', 'decided', 'WAITING FOR SOMETHING']) {
      const beside = runs({}, { state });
      expect(beside.pending_approval?.execution_id).toBe(EXECUTION);
      expect(offeredRelease({ features: ON, user, runs: beside })).toEqual(NOTHING_OFFERED);
    }
    // Twin: the same answer in the state `waiting`.
    expect(offeredRelease({ features: ON, user, runs: runs() })).toMatchObject({ decide: true, approve: true, reject: true });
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
      rejectNote: null,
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

  it('says that approving is not open through the portal, and what a rejection is there, for a pipeline that takes its approval only with a release receipt (REL-05)', () => {
    const required = 'this pipeline\'s canary takes a production approval only from the approver the pipeline names, with the release receipt as its summary; an approval given here would fail the execution, so none can be taken; a rejection can (REL-05-N)';
    const notKnown = 'whether this pipeline takes its production approval only with a release receipt is not known, so no approval can be taken; a rejection can (REL-05-N)';
    for (const sentence of [required, notKnown]) {
      // To a person who may decide, the proposer of an approved change included: the rule is about the pipeline.
      expect(offeredRelease({ features: ON, user, runs: runs({}, { can_approve: false, approve_refusal: sentence }) })).toEqual({
        decide: true,
        approve: false,
        reject: true,
        attest: false,
        note: null,
        approveNote: `Approving is not open through the portal: ${sentence}.`,
        rejectNote: RECEIPT_REJECTION_NOTE,
      });
      // No attestation is asked for an approval that cannot be given.
      expect(offeredRelease({ features: ON, user, runs: runs({}, { can_approve: false, approve_refusal: sentence, attestation_required: true }) }).attest).toBe(false);
    }
    expect(RECEIPT_RULE).toBe('REL-05');
    expect(RECEIPT_REJECTION_NOTE).toBe(
      'In a pipeline that takes its production approval only with a release receipt, a rejection is final for the execution: exactly one answer to the approval is taken, so a retry of the stage cannot release it either. A release then starts again as a new execution.',
    );
    // Twins. Another rule that keeps Reject open is about the person or the release, and is worded as before.
    for (const other of [
      'the proposer of a change that was approved for this Workstream in the last 30 days cannot approve its release; another person approves, and the proposer may still reject (REL-03-N)',
      'the evaluation gate of this execution is Failed; an approval needs it to have succeeded (REL-04-N)',
    ]) {
      expect(offeredRelease({ features: ON, user, runs: runs({}, { can_approve: false, approve_refusal: other }) })).toMatchObject({
        approveNote: `Approving is not open to you: ${other}.`,
        rejectNote: null,
      });
    }
    // The rule is read where the API puts it, at the end of the sentence, and nowhere else in it.
    const elsewhere = 'REL-05 is named here and the sentence ends on another rule (REL-04-N)';
    expect(offeredRelease({ features: ON, user, runs: runs({}, { can_approve: false, approve_refusal: elsewhere }) }).rejectNote).toBeNull();
    // An approval the API says is open is offered, whatever sentence comes with it.
    expect(offeredRelease({ features: ON, user, runs: runs({}, { can_approve: true, approve_refusal: required }) })).toMatchObject({ approve: true, approveNote: null, rejectNote: null });
    // A person to whom nothing is open is told that, in the API's words, and nothing about a rejection.
    expect(offeredRelease({ features: ON, user, runs: runs({}, { can_approve: false, can_reject: false, approve_refusal: required }) })).toMatchObject({
      decide: false,
      note: `No decision on this release is open to you: ${required}.`,
      rejectNote: null,
    });
  });

  it('asks for the attestation exactly where the API says an approval needs it', () => {
    expect(offeredRelease({ features: ON, user, runs: runs({}, { attestation_required: true }) }).attest).toBe(true);
    expect(offeredRelease({ features: ON, user, runs: runs() }).attest).toBe(false);
    // Not where approving is not open: a rejection needs none.
    expect(offeredRelease({ features: ON, user, runs: runs({}, { attestation_required: true, can_approve: false }) }).attest).toBe(false);
    // And on the boolean `true` alone.
    for (const value of NOT_A_BOOLEAN) {
      expect(offeredRelease({ features: ON, user, runs: runs({}, { attestation_required: value }) })).toMatchObject({ decide: true, approve: true, attest: false });
    }
    expect(ATTEST_HINT).toContain('This pipeline has no evaluation gate');
    expect(ATTEST_MISSING).toBe('Tick the statement above to approve: this pipeline has no evaluation gate.');
  });

  it('offers nothing where the portal’s configuration does not switch release approval on, and says so', () => {
    for (const features of [{ governedActions: true }, { governedActions: false, releaseApproval: true }, {}, null]) {
      expect(offeredRelease({ features, user, runs: runs() })).toMatchObject({ decide: false, approve: false, reject: false, note: NOT_ENABLED_NOTE });
    }
    expect(NOT_ENABLED_NOTE).toContain('The approval can be answered in AWS CodePipeline.');
    expect(NOT_ENABLED_NOTE).toBe('No decision is offered here: the configuration of this portal does not switch release approval on. The approval can be answered in AWS CodePipeline.');
  });

  it('sends nobody to AWS CodePipeline to approve a pipeline that takes its approval only with a release receipt (REL-05)', () => {
    for (const sentence of [
      'this pipeline\'s canary takes a production approval only from the approver the pipeline names, with the release receipt as its summary; an approval given here would fail the execution, so none can be taken; a rejection can (REL-05-N)',
      'whether this pipeline takes its production approval only with a release receipt is not known, so no approval can be taken; a rejection can (REL-05-N)',
    ]) {
      const receipt = runs({}, { can_approve: false, approve_refusal: sentence });
      for (const features of [{ governedActions: true }, { governedActions: false, releaseApproval: true }, {}, null]) {
        expect(offeredRelease({ features, user, runs: receipt })).toMatchObject({ decide: false, approve: false, reject: false, note: NOT_ENABLED_RECEIPT_NOTE, rejectNote: null });
      }
    }
    expect(NOT_ENABLED_RECEIPT_NOTE).toBe(
      'No decision is offered here: the configuration of this portal does not switch release approval on. In AWS CodePipeline an approval of this pipeline may be taken only from the approver the pipeline names, with the release receipt as its summary.',
    );
    expect(NOT_ENABLED_RECEIPT_NOTE).not.toContain('can be answered');
  });

  it('offers nothing when the decision could not be addressed or could not name its evidence', () => {
    const noCell = runs({ pending_approval: { execution_id: EXECUTION, stage: 'Prod', action: 'ProdApproval' } });
    expect(offeredRelease({ features: ON, user, runs: noCell })).toMatchObject({ decide: false, note: NO_CELL_NOTE });
    for (const evidence of [null, { ...EVIDENCE, evidence_sha256: '' }, { ...EVIDENCE, evidence_sha256: 'not a hash' }]) {
      expect(offeredRelease({ features: ON, user, runs: runs({ release_evidence: evidence }) })).toMatchObject({ decide: false, note: NO_EVIDENCE_NOTE });
    }
  });

  /** A decision the pipeline took a minute after the approval of the fixture began to wait. */
  const SENT_AT = Date.parse('2026-11-30T03:01:01Z');
  const SENT: SentDecision = { executionId: EXECUTION, decidedAt: '2026-11-30T03:01:00Z', sentAt: SENT_AT, settled: false };
  const waitingAt = (waiting_since: string | null): EvalRuns => runs({ pending_approval: { ...(runs().pending_approval as PendingApproval), waiting_since } });

  it('does not offer a second decision on the execution a decision was just sent for', () => {
    expect(offeredRelease({ features: ON, user, runs: runs(), sent: SENT })).toMatchObject({ decide: false, note: JUST_DECIDED_NOTE });
    // Another execution that waits by now is offered as usual.
    expect(offeredRelease({ features: ON, user, runs: runs(), sent: { ...SENT, executionId: '99999999-2222-4333-8444-555555555555' } }).decide).toBe(true);
    // Twin: a page that sent nothing offers as usual.
    expect(offeredRelease({ features: ON, user, runs: runs(), sent: null }).decide).toBe(true);
  });

  it('offers the decision again when the approval of the same execution waits anew: the stage was retried (REL-WEB-2)', () => {
    // The approval began to wait after the pipeline took the answer, so it is another approval of the same execution.
    const retried = waitingAt('2026-11-30T09:30:00Z');
    expect(awaitsSentDecision(SENT, retried)).toBe(false);
    expect(offeredRelease({ features: ON, user, runs: retried, sent: SENT })).toMatchObject({ decide: true, approve: true, reject: true, note: null });
    // Twins: the approval that was answered (it waits since before the answer), and one whose time is not known, stay held back.
    expect(awaitsSentDecision(SENT, runs())).toBe(true);
    expect(awaitsSentDecision(SENT, waitingAt(null))).toBe(true);
    expect(offeredRelease({ features: ON, user, runs: waitingAt(null), sent: SENT })).toMatchObject({ decide: false, note: JUST_DECIDED_NOTE });
    // Without the time the pipeline took the answer at, the two times cannot be compared, and the decision stays held back.
    expect(awaitsSentDecision({ ...SENT, decidedAt: null }, retried)).toBe(true);
  });

  it('lets go of the decision it sent once a read no longer lists its approval as waiting (REL-WEB-2)', () => {
    const nothingWaits = runs({ pending_approval: null, release_evidence: null }, { state: 'none', can_approve: false, can_reject: false });
    const settled = afterRead(SENT, nothingWaits);
    expect(settled).toEqual({ ...SENT, settled: true });
    // The same execution waits again later, whenever that is and whatever its time says: the decision is offered.
    expect(awaitsSentDecision(settled, waitingAt(null))).toBe(false);
    expect(offeredRelease({ features: ON, user, runs: waitingAt(null), sent: settled })).toMatchObject({ decide: true, note: null });
    // Another execution that waits says the same of the one that was answered.
    const other = runs({ pending_approval: { ...(runs().pending_approval as PendingApproval), execution_id: '99999999-2222-4333-8444-555555555555' } });
    expect(afterRead(SENT, other)?.settled).toBe(true);
    // Twin: a read that still lists the approval that was answered settles nothing.
    expect(afterRead(SENT, runs())).toBe(SENT);
    expect(afterRead(SENT, waitingAt(null))).toBe(SENT);
  });

  it('settles nothing on an answer that does not say whether the approval waits (REL-WEB-2)', () => {
    // The evidence could not be read again, or the state is not known: neither says that the approval is gone.
    expect(afterRead(SENT, NOTHING)).toBe(SENT);
    expect(afterRead(SENT, null)).toBe(SENT);
    for (const state of ['not_readable', 'not_decidable', 'not_active', 'no_pipeline', 'paused']) {
      expect(afterRead(SENT, runs({ pending_approval: null, release_evidence: null }, { state }))).toBe(SENT);
    }
    expect(afterRead(null, runs())).toBeNull();
  });

  it('holds a decision back for a limited time only: a person who reads again after it is offered what waits (REL-WEB-2)', () => {
    // The approval's time is not known, and every read still lists the same execution as waiting:
    // the page cannot tell a read that is behind from an approval that waits anew, and must not
    // hold the decision back for as long as the tab stays open.
    expect(JUST_DECIDED_HOLD_MS).toBe(120_000);
    const later = afterHold(SENT, SENT_AT + JUST_DECIDED_HOLD_MS);
    expect(later).toEqual({ ...SENT, settled: true });
    expect(offeredRelease({ features: ON, user, runs: waitingAt(null), sent: later })).toMatchObject({ decide: true, note: null });
    // Twins: within the time a read that is behind is still what it most likely is, and the decision stays held back.
    expect(afterHold(SENT, SENT_AT + JUST_DECIDED_HOLD_MS - 1)).toBe(SENT);
    expect(afterHold(SENT, SENT_AT)).toBe(SENT);
    expect(offeredRelease({ features: ON, user, runs: waitingAt(null), sent: afterHold(SENT, SENT_AT + 5_000) })).toMatchObject({ decide: false, note: JUST_DECIDED_NOTE });
    expect(afterHold(null, SENT_AT)).toBeNull();
    // The time is looked at when the person asks for the evidence again, and the page then reads it.
    expect(panelSrc).toContain('setSent((was) => afterHold(was, askedAt));');
    expect(panelSrc).toContain('sentAt: answeredAt,');
  });

  it('says how long ago the decision was no longer than it knows, and offers the way to read again (REL-WEB-2)', () => {
    expect(JUST_DECIDED_NOTE).toBe('A decision on this execution was sent from this page, and the pipeline still lists its approval as waiting. Read the evidence again to see whether it still does.');
    expect(JUST_DECIDED_NOTE).not.toContain('a moment ago');
    // The note asks for a read, so the page offers one beside it.
    expect(panelSrc).toContain('{offered.note === JUST_DECIDED_NOTE && (');
  });

  it('offers nothing when nothing waits', () => {
    for (const state of ['none', 'not_readable', 'not_decidable', 'paused_elsewhere', 'not_active']) {
      expect(offeredRelease({ features: ON, user, runs: runs({ pending_approval: null, release_evidence: null }, { state, can_approve: true, can_reject: true }) }).decide).toBe(false);
    }
    expect(offeredRelease({ features: ON, user, runs: NOTHING })).toEqual({ decide: false, approve: false, reject: false, attest: false, note: null, approveNote: null, rejectNote: null });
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
    expect(DECISION_EFFECTS[1]).toContain('Rejecting fails the execution at this approval');
    expect(DECISION_EFFECTS[2]).toContain('seven days, unless the pipeline sets another');
    expect(panelSrc).toContain('{DECISION_EFFECTS.map((effect) => (');
  });

  it('says of a rejection only what holds for every pipeline, and never that production is untouched (REL-WEB-1)', () => {
    // A Workstream with a Tool Gateway has its production roles deployed by a stage before this
    // approval (ProdGatewayApproval), so "nothing of it is deployed to production" is not true of it.
    expect(DECISION_EFFECTS[1]).toBe(
      'Rejecting fails the execution at this approval, and nothing that follows the approval in the production stage runs. What the pipeline deployed before the approval stays as it is. A later execution asks for approval again.',
    );
    const said = [...DECISION_EFFECTS, releaseMessage('reject', { outcome: 'allowed' }).text].join(' ');
    expect(said).not.toMatch(/nothing of it|is deployed to production|production is untouched/i);
    // The same is drawn for both approval actions of the Workload pipeline: the name of the action is not read for it.
    const drawnFor = (action: string) =>
      renderToStaticMarkup(
        createElement(
          UserProvider,
          null,
          createElement(FeaturesProvider, { value: ON }, createElement(ReleaseApprovalPanel, { runs: runs({ pending_approval: { ...(runs().pending_approval as PendingApproval), action } }), onDecided: () => undefined })),
        ),
      );
    for (const action of ['ProdGatewayApproval', 'ProdApproval']) {
      expect(drawnFor(action)).toContain(DECISION_EFFECTS[1]);
      expect(drawnFor(action)).not.toMatch(/nothing of it is deployed to production/);
    }
    // Twin: what an approval is said to do is unchanged.
    expect(DECISION_EFFECTS[0]).toBe('Approving lets the execution go on with what follows the approval in the production stage. The pipeline deploys; the portal only hands over the decision.');
  });

  /** What the API says of a Workstream with a Tool Gateway: its roles stage runs before the approval. */
  const ROLES = 'The stage RegistryRoles of this execution has already deployed the roles of the Workstream in the production account';

  it('says what this execution deployed before the approval only where the API says it, in the API’s words (REL-WEB-1)', () => {
    const gateway = { execution_id: EXECUTION, stage: 'Prod', action: 'ProdGatewayApproval', deployed_before: [ROLES, `It ran in account ${'5'.repeat(12)}.`] };
    expect(beforeApproval(gateway)).toEqual({
      lead: DEPLOYED_BEFORE_LEAD,
      // Shown as sent: closed as a sentence, and with an account id masked.
      sentences: [`${ROLES}.`, 'It ran in account ••••5555.'],
    });
    expect(DEPLOYED_BEFORE_LEAD).toBe('Before this approval, this execution has already done the following, which a rejection does not take back:');
    // The API says that nothing was: the page says so as the API's word, and not as its own.
    expect(beforeApproval({ execution_id: EXECUTION, action: 'ProdApproval', deployed_before: [] })).toEqual({ lead: NOTHING_DEPLOYED_BEFORE, sentences: [] });
    expect(NOTHING_DEPLOYED_BEFORE).toBe(
      'The API reports no deployment action of this execution that succeeded in the account of the Workstream’s production cell before this approval. That says nothing of what a build action of the pipeline did.',
    );
  });

  it('claims nothing about what was deployed before the approval when the API does not say (REL-WEB-1)', () => {
    // An API that does not send the field, whatever the approval action is called: the name alone says nothing the page relies on.
    for (const action of ['ProdGatewayApproval', 'ProdApproval']) {
      expect(beforeApproval({ execution_id: EXECUTION, stage: 'Prod', action })).toBeNull();
      expect(beforeApproval({ execution_id: EXECUTION, stage: 'Prod', action, deployed_before: null })).toBeNull();
    }
    expect(beforeApproval(null)).toBeNull();
    // A value that is not a list of sentences is not read as "nothing was deployed".
    for (const value of ['none', 0, {}, [null], [''], [7]]) {
      expect(beforeApproval({ execution_id: EXECUTION, deployed_before: value as never })).toBeNull();
    }
  });

  it('repeats after a rejection what the API said was deployed before it, and nothing when it said nothing (REL-WEB-1)', () => {
    const base = 'The rejection was handed to the pipeline. The execution fails at the approval, and nothing that follows the approval in the production stage runs. What the pipeline deployed before the approval stays as it is.';
    expect(releaseMessage('reject', { outcome: 'allowed' }, beforeApproval({ execution_id: EXECUTION, deployed_before: [ROLES] })).text).toBe(
      `${base} As the API read this execution before the decision: ${ROLES}.`,
    );
    expect(releaseMessage('reject', { outcome: 'allowed' }, beforeApproval({ execution_id: EXECUTION, deployed_before: [] })).text).toBe(`${base} ${NOTHING_DEPLOYED_BEFORE}`);
    expect(releaseMessage('reject', { outcome: 'allowed' }, null).text).toBe(base);
    expect(releaseMessage('reject', { outcome: 'allowed' }).text).toBe(base);
    // An approval undoes nothing either, and its message says nothing of it.
    expect(releaseMessage('approve', { outcome: 'allowed' }, beforeApproval({ execution_id: EXECUTION, deployed_before: [ROLES] })).text).toBe(
      'The approval was handed to the pipeline. The execution goes on with what follows the approval in the production stage.',
    );
    // The page keeps what the API said of the approval it sent the decision for.
    expect(panelSrc).toContain('before: beforeApproval(pending),');
    expect(panelSrc).toContain('releaseMessage(decided.decision, decided.result, decided.before)');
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
      text: 'The rejection was handed to the pipeline. The execution fails at the approval, and nothing that follows the approval in the production stage runs. What the pipeline deployed before the approval stays as it is.',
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
    expect(panelSrc).toContain("const unattested = decision === 'approve' && offered.attest && !entered.attested;");
    expect(panelSrc).toContain('if (problem || unattested) return;');
  });
});

describe('what a person entered, and the approval it was entered for (W5R-02)', () => {
  const OTHER_EXECUTION = '99999999-2222-4333-8444-555555555555';
  const OTHER_SHA = 'ef'.repeat(32);
  /** A pipeline with no evaluation gate: an approval needs the statement that the evidence was reviewed. */
  const first = runs({}, { attestation_required: true });
  /** What a read shows after the first execution was answered: another execution waits, with evidence of its own. */
  const second = runs(
    {
      pending_approval: { ...(first.pending_approval as PendingApproval), execution_id: OTHER_EXECUTION },
      release_evidence: { ...EVIDENCE, execution_id: OTHER_EXECUTION, source_revision: 'ffff0000', evidence_sha256: OTHER_SHA },
    },
    { attestation_required: true },
  );
  /** The person ticks the statement and types a reason while the first execution is shown. */
  const ticked = () => withAttestation(withReason(NO_ENTRY, first, REASON), first, true);

  it('names what a person is shown by the execution and the evidence beside it', () => {
    expect(evidenceKey(first)).toBe(`${EXECUTION}\u0000${SHA}`);
    expect(evidenceKey(second)).toBe(`${OTHER_EXECUTION}\u0000${OTHER_SHA}`);
    // Nothing waits, or the evidence carries no well-formed reference: there is nothing a statement could be about.
    expect(evidenceKey(NOTHING)).toBeNull();
    expect(evidenceKey(runs({ release_evidence: null }))).toBeNull();
    expect(evidenceKey(runs({ release_evidence: { ...EVIDENCE, evidence_sha256: 'not a hash' } }))).toBeNull();
    expect(evidenceKey(null)).toBeNull();
  });

  it('holds the statement and the reason for the approval they were given for', () => {
    expect(enteredFor(ticked(), first)).toEqual({ reason: REASON, attested: true });
    expect(releaseRequest('approve', first, enteredFor(ticked(), first).reason, enteredFor(ticked(), first).attested)?.body).toMatchObject({
      execution_id: EXECUTION,
      evidence_sha256: SHA,
      evidence_attested: true,
    });
    expect(enteredFor(NO_ENTRY, first)).toEqual({ reason: '', attested: false });
  });

  it('carries neither the statement nor the reason to another execution’s evidence', () => {
    // The first execution was answered meanwhile (409, REL-02-N), and the evidence, read again, is the second one's.
    expect(enteredFor(ticked(), second)).toEqual({ reason: '', attested: false });
    // So no request is built until a reason is typed for it, and the one built then carries no statement: it has to be given again.
    expect(releaseRequest('approve', second, enteredFor(ticked(), second).reason, enteredFor(ticked(), second).attested)).toBeNull();
    const body = releaseRequest('approve', second, REASON, enteredFor(ticked(), second).attested)?.body;
    expect(body).toMatchObject({ execution_id: OTHER_EXECUTION, evidence_sha256: OTHER_SHA });
    expect(body).not.toHaveProperty('evidence_attested');
    // Given again for the second execution, it is sent with the second execution.
    const again = withAttestation(withReason(ticked(), second, REASON), second, true);
    expect(enteredFor(again, second)).toEqual({ reason: REASON, attested: true });
    // And it is then no longer a statement about the first.
    expect(enteredFor(again, first)).toEqual({ reason: '', attested: false });
  });

  it('drops the statement, and keeps the reason, when the evidence of the same execution changed', () => {
    const changed = runs({ release_evidence: { ...EVIDENCE, contained: true, evidence_sha256: OTHER_SHA } }, { attestation_required: true });
    expect(enteredFor(ticked(), changed)).toEqual({ reason: REASON, attested: false });
  });

  it('keeps both when the same evidence comes back: a read that changed nothing costs the person nothing', () => {
    const same = runs({}, { attestation_required: true });
    expect(same).not.toBe(first);
    expect(enteredFor(ticked(), same)).toEqual({ reason: REASON, attested: true });
  });

  it('takes no statement about evidence that has no reference, and unticks only what was ticked', () => {
    const unnamed = runs({ release_evidence: { ...EVIDENCE, evidence_sha256: '' } }, { attestation_required: true });
    expect(enteredFor(withAttestation(NO_ENTRY, unnamed, true), unnamed).attested).toBe(false);
    expect(enteredFor(withAttestation(ticked(), first, false), first)).toEqual({ reason: REASON, attested: false });
    // Typing a reason leaves a statement given for the same evidence as it is.
    expect(enteredFor(withReason(ticked(), first, `${REASON} Checked twice.`), first)).toEqual({ reason: `${REASON} Checked twice.`, attested: true });
  });

  it('is what the panel draws and sends: the box and the reason follow the approval that is shown', () => {
    expect(panelSrc).toContain('const entered = enteredFor(entry, runs);');
    expect(panelSrc).toContain('checked={entered.attested}');
    expect(panelSrc).toContain('value={entered.reason}');
    expect(panelSrc).toContain('setEntry((held) => withAttestation(held, runs, e.target.checked));');
    expect(panelSrc).toContain('setEntry((held) => withReason(held, runs, e.target.value));');
    expect(panelSrc).toContain('const request = releaseRequest(decision, runs, entered.reason, entered.attested);');
    // The panel keeps no tick and no reason of its own beside them.
    expect(panelSrc).not.toMatch(/useState\(false\);\s*\/\/ attested|setAttested\(|setReason\(/);
  });

  it('reads the evidence again by itself after a refusal, and offers nothing on the answer the refusal contradicted while it does', () => {
    expect(panelSrc).toContain('if (rereadsEvidence(err)) onDecided();');
    // While the evidence is read again both buttons are disabled, and the page says why.
    const markup = renderToStaticMarkup(
      createElement(UserProvider, null, createElement(FeaturesProvider, { value: ON }, createElement(ReleaseApprovalPanel, { runs: first, reading: true, onDecided: () => undefined }))),
    );
    const drawnButtons = [...markup.matchAll(/<button\b([^>]*)>([^<]*)<\/button>/g)].map((m) => `${m[2]}${/\sdisabled=""/.test(m[1]) ? ' (disabled)' : ''}`);
    expect(drawnButtons).toEqual(['Approve release (disabled)', 'Reject release (disabled)']);
    expect(markup).toContain(READING_AGAIN_NOTE);
    expect(READING_AGAIN_NOTE).toBe('The evidence is being read again. A decision can be taken on what it shows then.');
    expect(panelSrc).toContain('if (busy || reading) return;');
    // Twin: an answer that is not being read again offers both, and says nothing of the kind.
    const idle = renderToStaticMarkup(
      createElement(UserProvider, null, createElement(FeaturesProvider, { value: ON }, createElement(ReleaseApprovalPanel, { runs: first, onDecided: () => undefined }))),
    );
    expect(idle).not.toContain(READING_AGAIN_NOTE);
    expect([...idle.matchAll(/<button\b([^>]*)>([^<]*)<\/button>/g)].filter((m) => /\sdisabled=""/.test(m[1]))).toEqual([]);
    // The view tells the panel when it reads again.
    expect(tabSrc).toContain('reading={loading}');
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
    expect(rows.map((row) => [row.key, row.action, row.outcome, row.told, row.pipelineNote])).toEqual([
      ['e5', 'release_approve', 'incomplete', '', ''],
      ['e4', 'release_approve', 'denied', '', ''],
      ['e3', 'release_reject', 'failed', '', NOT_CONFIRMED],
      ['e2', 'release_approve', 'allowed', 'Approved', ''],
    ]);
    expect(rows[3]).toMatchObject({ actor: 'lee@example.com', role: 'approver', execution: EXECUTION, reason: REASON });
    expect(releaseHistoryRows(null)).toEqual([]);
    expect(releaseActionLabel('release_approve')).toBe('Approve release');
    expect(releaseActionLabel('release_reject')).toBe('Reject release');
    expect(releaseActionLabel('release')).toBe('release');
  });

  it('says that the pipeline was told only of an answer the pipeline took (REL-WEB-3)', () => {
    // The pipeline service refused the answer (an SCP, a throttle, a validation error, or the approval
    // is gone): the function records the failure with what the approval still was, "InProgress".
    const refused = event({ event_id: 'e9', request_id: 'r9', outcome: 'failed', status_after: 'InProgress', reason: 'The pipeline service refused the answer (AccessDeniedException). Nothing was decided.' });
    const [row] = releaseHistoryRows([refused]);
    expect(row).toMatchObject({ outcome: 'failed', told: '', pipelineNote: NOT_TAKEN });
    expect(NOT_TAKEN).toBe('The pipeline refused this answer, and the approval was left waiting');
    // Twins: the two answers the pipeline can be told, on a decision it took.
    expect(releaseHistoryRows([event({ status_after: 'Approved' })])[0]).toMatchObject({ told: 'Approved', pipelineNote: '' });
    expect(releaseHistoryRows([event({ action: 'release_reject', status_after: 'Rejected' })])[0]).toMatchObject({ told: 'Rejected', pipelineNote: '' });
    // An answer of which it is not known whether it arrived is not one the pipeline was told.
    expect(releaseHistoryRows([event({ outcome: 'failed', status_after: 'unknown' })])[0]).toMatchObject({ told: '', pipelineNote: NOT_CONFIRMED });
  });

  it('never reads a word as an answer the pipeline was told unless the decision was taken (REL-WEB-3)', () => {
    // A failure or a refusal that carries "Approved" is not an approval; the word is shown as recorded.
    for (const outcome of ['failed', 'denied']) {
      expect(releaseHistoryRows([event({ outcome, status_after: 'Approved' })])[0]).toMatchObject({ told: '', pipelineNote: 'Status recorded: Approved' });
    }
    // A word this page does not know is shown as recorded too, and an event that says nothing says nothing.
    expect(releaseHistoryRows([event({ status_after: 'Superseded' })])[0]).toMatchObject({ told: '', pipelineNote: 'Status recorded: Superseded' });
    for (const status_after of [null, undefined, '', '  ']) {
      expect(releaseHistoryRows([event({ status_after })])[0]).toMatchObject({ told: '', pipelineNote: '' });
    }
  });

  it('says of a failure that carries no status that nothing was decided by it (REL-WEB-3)', () => {
    // Somebody else answered the approval, it expired, or the pipeline no longer has it: the API records the failure without a status.
    for (const status_after of [null, undefined, '']) {
      expect(releaseHistoryRows([event({ outcome: 'failed', status_after })])[0]).toMatchObject({ outcome: 'failed', told: '', pipelineNote: NOT_DECIDED });
    }
    expect(NOT_DECIDED).toBe('Nothing was decided by this request');
    // Twins: a refusal and an intent whose result never arrived say what they are by their outcome alone.
    expect(releaseHistoryRows([event({ outcome: 'denied', status_after: null })])[0].pipelineNote).toBe('');
    expect(releaseHistoryRows([event({ phase: 'intent', status_after: null })])[0]).toMatchObject({ outcome: 'incomplete', pipelineNote: '' });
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

  it('says in words that it is not known since when the approval waits, where the API does not say: never an empty place', () => {
    const waiting = runs().pending_approval as PendingApproval;
    const lead = 'Waiting for approval ProdGatewayApproval in stage Prod of ws1-orders-workload waits for an answer';
    // Null is what the API sends when it could not read the time. An absent field, an empty text and a text that is no time say as little.
    for (const waiting_since of [null, undefined, '', '   ', 'soon']) {
      const page = textOf(drawn(runs({ pending_approval: { ...waiting, waiting_since } })));
      expect(page.startsWith(`${lead}. ${WAITING_SINCE_NOT_KNOWN} Execution ${EXECUTION}.`)).toBe(true);
      expect(page).not.toContain(', since');
    }
    expect(WAITING_SINCE_NOT_KNOWN).toBe('When it began to wait is not known.');
    // Twin: a time the API sends is said as a time, and nothing is said to be unknown.
    const timed = textOf(drawn(runs()));
    expect(timed.startsWith(`${lead}, since `)).toBe(true);
    expect(timed).toContain(`. Execution ${EXECUTION}.`);
    expect(timed).not.toContain(WAITING_SINCE_NOT_KNOWN);
    // The decision is offered either way: the time decides nothing.
    expect(buttons(drawn(runs({ pending_approval: { ...waiting, waiting_since: null } })))).toEqual(['Approve release', 'Reject release']);
  });

  it('draws what the API says this execution deployed before the approval, and nothing of the kind when it does not say (REL-WEB-1)', () => {
    const said = 'The stage RegistryRoles of this execution has already deployed the roles of the Workstream in the production account.';
    const waiting = runs().pending_approval as PendingApproval;
    const withRoles = textOf(drawn(runs({ pending_approval: { ...waiting, deployed_before: [said] } })));
    expect(withRoles).toContain(`${DEPLOYED_BEFORE_LEAD} ${said}`);
    expect(textOf(drawn(runs({ pending_approval: { ...waiting, deployed_before: [] } })))).toContain(NOTHING_DEPLOYED_BEFORE);
    // An API that does not send the field: the general sentence stands alone.
    const silent = textOf(drawn(runs()));
    expect(silent).toContain('What the pipeline deployed before the approval stays as it is.');
    expect(silent).not.toContain(DEPLOYED_BEFORE_LEAD);
    expect(silent).not.toContain(NOTHING_DEPLOYED_BEFORE);
    expect(silent).not.toMatch(/nothing of it is deployed to production/);
  });

  it('draws Approve disabled with the API’s reason beside it when only rejecting is open: the two-person rule', () => {
    const refusal = 'the proposer of a change that was approved for this Workstream in the last 30 days cannot approve its release; another person approves, and the proposer may still reject (REL-03-N)';
    const markup = drawn(runs({}, { can_approve: false, approve_refusal: refusal }));
    expect(buttons(markup)).toEqual(['Approve release (disabled)', 'Reject release']);
    expect(markup).toContain('aria-describedby="release-approve-unavailable"');
    expect(textOf(markup)).toContain(`Approving is not open to you: ${refusal}.`);
  });

  it('draws Approve disabled for a pipeline that takes its approval only with a release receipt, says what a rejection is there, and sends nobody to approve elsewhere (REL-05)', () => {
    const refusal = 'this pipeline\'s canary takes a production approval only from the approver the pipeline names, with the release receipt as its summary; an approval given here would fail the execution, so none can be taken; a rejection can (REL-05-N)';
    const markup = drawn(runs({}, { can_approve: false, approve_refusal: refusal }));
    expect(buttons(markup)).toEqual(['Approve release (disabled)', 'Reject release']);
    const page = textOf(markup);
    expect(page).toContain(`Approving is not open through the portal: ${refusal}.`);
    expect(page).not.toContain('Approving is not open to you');
    expect(page).toContain(RECEIPT_REJECTION_NOTE);
    // Each button names the paragraph that is about it, and each paragraph is there once.
    expect(markup).toMatch(/<button\b[^>]*\bdisabled=""[^>]*\baria-describedby="release-approve-unavailable"[^>]*>Approve release<\/button>/);
    expect(markup).toMatch(/<button\b[^>]*\baria-describedby="release-reject-note"[^>]*>Reject release<\/button>/);
    expect(markup.match(/id="release-approve-unavailable"/g)).toHaveLength(1);
    expect(markup.match(/id="release-reject-note"/g)).toHaveLength(1);
    // Nothing on the page says that the approval can be given somewhere else by whoever reads it.
    expect(page).not.toMatch(/console/i);
    expect(page).not.toContain('can be answered in AWS CodePipeline');
    expect(page).not.toContain('Decide it in');
    // What a rejection does in every pipeline is still said, and so is whose name the pipeline keeps.
    expect(page).toContain('Rejecting fails the execution at this approval');
    expect(page).toContain(RECORD_NOTE);
    // Twin: for the two-person rule the page says none of it, and Reject names no paragraph.
    const proposer = drawn(runs({}, { can_approve: false, approve_refusal: 'the proposer of a change that was approved for this Workstream in the last 30 days cannot approve its release; another person approves, and the proposer may still reject (REL-03-N)' }));
    expect(textOf(proposer)).not.toContain(RECEIPT_REJECTION_NOTE);
    expect(proposer).not.toContain('release-reject-note');
    // Twin: with both decisions open neither paragraph is drawn.
    const open = drawn(runs());
    expect(open).not.toContain('release-reject-note');
    expect(open).not.toContain('release-approve-unavailable');
    // In a portal whose configuration does not switch release approval on, nobody is sent to the pipeline to approve.
    const off = textOf(drawn(runs({}, { can_approve: false, approve_refusal: refusal }), { governedActions: true }));
    expect(off).toContain(NOT_ENABLED_RECEIPT_NOTE);
    expect(off).not.toContain('can be answered in AWS CodePipeline');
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

  it('says that the pipeline is paused at a step the portal does not decide, with the stage and the step, and draws no button', () => {
    const step = { stage: 'RegistryRoles', action: 'GatewayPermissionReady', execution_id: EXECUTION, since: null };
    const answer = (approval: Partial<ReleaseApproval>) => runs({ pending_approval: null, release_evidence: null }, { state: 'paused_elsewhere', can_approve: false, can_reject: false, ...approval });
    const one = drawn(answer({ paused_at: [step], paused_more: 0 }));
    expect(textOf(one)).toBe(
      `Release approval The pipeline is paused at a step the portal does not decide. This agent’s pipeline waits at a manual approval that is not its production approval: GatewayPermissionReady in stage RegistryRoles. Execution ${EXECUTION}. This step is answered in the pipeline, in AWS CodePipeline, and not in the portal. No production approval waits, so there is nothing to decide here.`,
    );
    // Nothing to press, to type or to tick, also for a person who may decide a release and in an answer that says so.
    const open = drawn(answer({ paused_at: [step], can_approve: true, can_reject: true, attestation_required: true }));
    for (const markup of [one, open]) {
      expect(buttons(markup)).toEqual([]);
      expect(markup).not.toMatch(/<(button|textarea|input|select|a)\b/);
      expect(markup).not.toContain('Waiting for approval');
      expect(markup).not.toContain('No approval waits');
    }
    // Several steps, a time where the API says one, and a count of what is not listed.
    const hold = { stage: 'Assets', action: 'AssetsQualifiedBeforeRegistryRoles', execution_id: '99999999-2222-4333-8444-555555555555', since: '2026-12-04T09:00:00Z' };
    const several = textOf(drawn(answer({ paused_at: [hold, step], paused_more: 2 })));
    expect(several.startsWith('Release approval The pipeline is paused at steps the portal does not decide. This agent’s pipeline waits at manual approvals that are not its production approval: AssetsQualifiedBeforeRegistryRoles in stage Assets, since ')).toBe(true);
    expect(several).toContain(`. Execution 99999999-2222-4333-8444-555555555555. GatewayPermissionReady in stage RegistryRoles. Execution ${EXECUTION}. 2 more manual approvals, which are not listed here.`);
    expect(several.endsWith('These steps are answered in the pipeline, in AWS CodePipeline, and not in the portal. No production approval waits, so there is nothing to decide here.')).toBe(true);
    // Without a list the API's sentence stands, as sent.
    const said = 'The pipeline is paused at the manual approval GatewayPermissionReady in stage RegistryRoles. That step is not the production approval: it is answered in the pipeline, in AWS CodePipeline, and not in the portal. No production approval waits.';
    expect(textOf(drawn(answer({ detail: said })))).toBe(`Release approval The pipeline is paused at a step the portal does not decide. ${said}`);
    // The panel draws the steps through the view rule, and reads the fields nowhere itself.
    expect(panelSrc).toContain('{note?.steps && note.steps.length > 0 && (');
    expect(panelSrc).not.toMatch(/paused_at|paused_more/);
  });

  it('lists the decisions taken before under the note of a pause, the approval that preceded it included', () => {
    const decisions: ReleaseDecisionEvent[] = [
      { event_id: 'e1', request_id: 'r1', at: '2026-11-29T10:00:00Z', phase: 'result', action: 'release_approve', outcome: 'allowed', reason: REASON, actor_label: 'lee@example.com', actor_role: 'approver', status_after: 'Approved', execution_id: EXECUTION },
    ];
    const review = { stage: 'Prod', action: 'AgenticAI-ws1-orders-prod-ToolGateway.ProdToolGatewayPlanReview', execution_id: EXECUTION, since: null };
    const markup = drawn(runs({ pending_approval: null, release_evidence: null, release_decisions: decisions }, { state: 'paused_elsewhere', can_approve: false, can_reject: false, paused_at: [review] }));
    const page = textOf(markup);
    expect(page).toContain('AgenticAI-ws1-orders-prod-ToolGateway.ProdToolGatewayPlanReview in stage Prod.');
    expect(page).toContain('lee@example.com approver Approve release Pipeline told: Approved Allowed');
    expect(buttons(markup)).toEqual([]);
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

  it('draws an answer the pipeline refused as one it did not take, never as one it was told (REL-WEB-3)', () => {
    const decisions: ReleaseDecisionEvent[] = [
      { event_id: 'e3', request_id: 'r3', at: '2026-11-29T12:00:00Z', phase: 'result', action: 'release_approve', outcome: 'failed', reason: 'The pipeline service refused the answer (AccessDeniedException). Nothing was decided.', actor_label: 'lee@example.com', actor_role: 'approver', status_after: 'InProgress', execution_id: EXECUTION },
      { event_id: 'e2', request_id: 'r2', at: '2026-11-29T11:00:00Z', phase: 'result', action: 'release_reject', outcome: 'failed', reason: 'It is not known whether the pipeline received the decision (InternalFailure).', actor_label: 'lee@example.com', actor_role: 'approver', status_after: 'unknown', execution_id: EXECUTION },
    ];
    const page = textOf(drawn(runs({ pending_approval: null, release_evidence: null, release_decisions: decisions }, { state: 'none' })));
    expect(page).toContain('lee@example.com approver Approve release The pipeline refused this answer, and the approval was left waiting Failed');
    expect(page).toContain('lee@example.com approver Reject release Not known whether the pipeline received it Failed');
    expect(page).not.toContain('Pipeline told');
    expect(page).not.toContain('InProgress');
  });

  it('draws nothing at all when there is nothing of a release approval to say', () => {
    expect(drawn(NOTHING)).toBe('');
    expect(drawn(runs({ pending_approval: null, release_evidence: null }, { state: 'not_active', detail: 'Release approval is not switched on in this deployment.' }))).toBe('');
  });
});
