// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
/// <reference types="node" />
import { existsSync, readFileSync } from 'node:fs';
import { afterEach, describe, expect, it, vi } from 'vitest';
import client, { ApiRequestError } from '../api/client';
import type { CatalogTool, McpServer } from '../api/client';
import { PROPOSAL_EFFECT_NOTE } from '../components/governance/proposalAccess';
import type { OnboardingRepository } from '../config/runtimeConfig';
import { MAX_PULL_REQUEST_URL_LENGTH } from '../onboarding/intake';
import { REASON_MAX, REASON_MIN, reasonError, rolesPhrase, shortSha256 } from './decisionRules';
import detailSrc from './ProposalDetail.tsx?raw';
import formSrc from './ProposalForm.tsx?raw';
import { initialDirection, initialKind } from './ProposalForm';
import { PROPOSALS_NOT_SERVED, PROPOSALS_UNREADABLE } from './Proposals';
import listSrc from './Proposals.tsx?raw';
import { PROPOSAL_NOT_FOUND_TITLE, classifyProposalFailure, proposalsApi, type Proposal } from './proposalsClient';
import {
  ACKNOWLEDGED_NOTE,
  ACKNOWLEDGE_HINT,
  DECIDE_KIND_NOTE,
  DESCRIPTOR_IS_NOTE,
  DESCRIPTOR_LINK_HINT,
  DESCRIPTOR_LINK_NOTE,
  DIRECTIONS,
  EFFECT_NOTE,
  EMPTY_PROPOSAL,
  MAX_DESCRIPTOR_PATH,
  NOT_OFFERED_MODES_NOTE,
  OTHER_TENANT_PROPOSAL_NOTE,
  OWN_PROPOSAL_NOTE,
  STATE_OPTIONS,
  WHO_DECIDES,
  WHO_PROPOSES,
  WITHDRAW_NOTE,
  actingTenants,
  approvedTools,
  changeSummary,
  checkView,
  decisionMessage,
  defaultDescriptorPath,
  descriptorFile,
  descriptorLink,
  descriptorLinkNote,
  directionOf,
  effectNote,
  initialWorkstream,
  kindLabel,
  modeMismatch,
  modeWord,
  offeredProposalActions,
  proposalActionLabel,
  proposalHistoryRows,
  proposalInput,
  proposalKind,
  proposalServerErrors,
  proposalState,
  servedTools,
  settledStatus,
  statusView,
  tenantGateways,
  toolChanges,
  validateProposal,
  workstreamKey,
  workstreamLabel,
  workstreamOf,
  workstreamsOf,
  type ProposalDraft,
} from './proposalView';
import { CONFLICT_TITLE, FORBIDDEN_TITLE, type AuditEvent } from './registrationsClient';

const SHA = 'ab'.repeat(32);
const REASON = 'The gateway has logged clean decisions for two weeks.';

const PROPOSAL: Proposal = {
  proposal_id: 'p-0001',
  tenant_id: 'ws1',
  agent_id: 'orders-assistant',
  kind: 'policy_mode',
  change: { from: 'LOG_ONLY', to: 'ENFORCE' },
  status: 'proposed',
  reason: REASON,
  proposed_by_label: 'dana@example.com',
  proposed_by_role: 'security',
  proposed_at: '2026-11-30T03:00:00Z',
  proposed_by_me: false,
};

const SUBSCRIPTION: Proposal = { ...PROPOSAL, proposal_id: 'p-0002', kind: 'tool_subscription', change: { add: ['tool-echo'], remove: ['tool-old'] } };

const DECIDER = { can_decide_proposals: true, can_propose: true, portal_role: 'platform', registration_tenants: ['*'] };

function gateway(over: Partial<McpServer>): McpServer {
  return {
    id: 'gw-1',
    name: 'ws1-nonprod-gateway',
    kind: 'gateway',
    version: '1',
    available_tools: [],
    identity_status: 'none',
    lifecycle_state: 'approved',
    tenant_id: 'ws1',
    cedar_enforcement_mode: 'log_only',
    environment: 'nonprod',
    reader_status: 'ok',
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    ...over,
  };
}

describe('proposalsApi', () => {
  afterEach(() => vi.restoreAllMocks());

  it('reads with GET and writes with POST only, at the documented paths and with the documented bodies', async () => {
    const get = vi.spyOn(client, 'get').mockResolvedValue({ data: {} });
    const post = vi.spyOn(client, 'post').mockResolvedValue({ data: {} });
    const put = vi.spyOn(client, 'put').mockResolvedValue({ data: {} });
    const del = vi.spyOn(client, 'delete').mockResolvedValue({ data: {} });
    const input = { tenant_id: 'ws1', agent_id: 'orders-assistant', kind: 'policy_mode', change: { from: 'LOG_ONLY', to: 'ENFORCE' }, reason: REASON };

    await proposalsApi.list();
    await proposalsApi.list({ status: 'proposed', tenant_id: 'ws1', agent_id: 'orders-assistant' });
    await proposalsApi.get('p/1');
    await proposalsApi.create(input);
    await proposalsApi.approve('p-0001', 'Checked with the owner of the gateway.');
    await proposalsApi.reject('p-0001', 'The window was too quiet to tell.');
    await proposalsApi.withdraw('p-0001', 'Proposed for the wrong Workstream.');

    expect(get.mock.calls).toEqual([
      ['/proposals', { params: undefined }],
      ['/proposals', { params: { status: 'proposed', tenant_id: 'ws1', agent_id: 'orders-assistant' } }],
      ['/proposals/p%2F1'],
    ]);
    expect(post.mock.calls).toEqual([
      ['/proposals', input],
      ['/proposals/p-0001/approve', { reason: 'Checked with the owner of the gateway.' }],
      ['/proposals/p-0001/reject', { reason: 'The window was too quiet to tell.' }],
      ['/proposals/p-0001/withdraw', { reason: 'Proposed for the wrong Workstream.' }],
    ]);
    expect(put).not.toHaveBeenCalled();
    expect(del).not.toHaveBeenCalled();
  });

  it('words a failure like every other action, and a 404 as about the proposal', () => {
    const body = { detail: 'the proposer cannot decide their own proposal (PRO-03-N)', request_id: 'req-7' };
    expect(classifyProposalFailure(new ApiRequestError(body.detail, 403, body.detail, body), 'fallback')).toMatchObject({
      kind: 'forbidden',
      title: FORBIDDEN_TITLE,
      message: body.detail,
      requestId: 'req-7',
    });
    expect(classifyProposalFailure(new ApiRequestError('The proposal was decided already', 409), 'fallback')).toMatchObject({ kind: 'conflict', title: CONFLICT_TITLE });
    expect(classifyProposalFailure(new ApiRequestError('Proposal not found', 404), 'fallback')).toMatchObject({ kind: 'not_found', title: PROPOSAL_NOT_FOUND_TITLE });
    expect(classifyProposalFailure(new Error('offline'), 'The proposal could not be made')).toMatchObject({ kind: 'other', title: 'The proposal could not be made' });
  });
});

describe('kind, status and what a proposal changes', () => {
  it('knows the two kinds, and shows another word as recorded', () => {
    expect(proposalKind('policy_mode')).toBe('policy_mode');
    expect(proposalKind(' Tool_Subscription ')).toBe('tool_subscription');
    expect(proposalKind('guardrail')).toBeNull();
    expect(proposalKind(null)).toBeNull();
    expect(kindLabel('policy_mode')).toBe('Policy mode');
    expect(kindLabel('tool_subscription')).toBe('Tool subscriptions');
    expect(kindLabel('guardrail')).toBe('guardrail');
    expect(kindLabel('')).toBe('Not known');
  });

  it('reads the four states, takes "descriptor" for approved, and never a word it does not know', () => {
    expect(proposalState('proposed')).toBe('proposed');
    expect(proposalState('approved')).toBe('approved');
    expect(proposalState('descriptor')).toBe('approved');
    expect(proposalState('REJECTED')).toBe('rejected');
    expect(proposalState('withdrawn')).toBe('withdrawn');
    for (const word of ['pr_opened', 'publish_failed', 'merged', '', null, undefined]) expect(proposalState(word)).toBeNull();
    expect(statusView('proposed').label).toBe('Waiting for a decision');
    expect(statusView('descriptor').label).toBe('Approved');
    // A word of another design is shown as it is: it is not an approval this page can act on.
    expect(statusView('pr_opened')).toEqual({ label: 'pr_opened', cls: 'bg-slate-100 text-slate-700' });
    expect(statusView(null).label).toBe('Not known');
    expect(STATE_OPTIONS.map((o) => o.value)).toEqual(['proposed', 'approved', 'rejected', 'withdrawn']);
  });

  it('reads the two modes as the pipeline’s context value spells them, and the two changes between them', () => {
    expect(modeWord('log_only')).toBe('LOG_ONLY');
    expect(modeWord(' ENFORCE ')).toBe('ENFORCE');
    for (const word of ['OFF', 'none', '', null]) expect(modeWord(word)).toBeNull();
    expect(directionOf({ from: 'LOG_ONLY', to: 'ENFORCE' })).toBe('promote');
    expect(directionOf({ from: 'enforce', to: 'log_only' })).toBe('demote');
    // Neither of the two: attaching an engine, removing one, or a change to the same mode.
    for (const change of [{ from: 'OFF', to: 'LOG_ONLY' }, { from: 'ENFORCE', to: 'OFF' }, { from: 'ENFORCE', to: 'ENFORCE' }, {}, null]) {
      expect(directionOf(change)).toBeNull();
    }
    expect(DIRECTIONS.promote).toMatchObject({ from: 'LOG_ONLY', to: 'ENFORCE' });
    expect(DIRECTIONS.demote).toMatchObject({ from: 'ENFORCE', to: 'LOG_ONLY' });
    expect(NOT_OFFERED_MODES_NOTE).toContain('Only the change between logging and enforcing can be proposed.');
  });

  it('says in one line what a proposal changes, and no more than it says', () => {
    expect(changeSummary(PROPOSAL)).toBe('Policy mode: LOG_ONLY to ENFORCE');
    expect(changeSummary({ kind: 'policy_mode', change: { from: 'OFF', to: null } })).toBe('Policy mode: OFF to not said');
    expect(changeSummary(SUBSCRIPTION)).toBe('Tool subscriptions: add tool-echo; remove tool-old');
    expect(changeSummary({ kind: 'tool_subscription', change: { add: ['a', 'b'], remove: [] } })).toBe('Tool subscriptions: add a, b');
    expect(changeSummary({ kind: 'tool_subscription', change: null })).toBe('Tool subscriptions: no tool named');
    expect(changeSummary({ kind: 'guardrail', change: {} })).toBe('guardrail: a change this page cannot describe');
    expect(toolChanges({ add: ['a', '', 7 as unknown as string], remove: null })).toEqual({ add: ['a'], remove: [] });
    expect(workstreamLabel(PROPOSAL)).toBe('ws1/orders-assistant');
    expect(workstreamLabel({ tenant_id: 'ws1', agent_id: null })).toBe('ws1');
    expect(workstreamLabel({})).toBe('Not said');
  });
});

describe('what a descriptor is, said wherever one is offered or shown', () => {
  it('says for each kind that approving changes nothing, and that the change waits for the merge and the pipeline', () => {
    for (const kind of ['policy_mode', 'tool_subscription'] as const) {
      expect(EFFECT_NOTE[kind]).toContain('Approving this proposal changes nothing that is deployed.');
      expect(EFFECT_NOTE[kind]).toContain('only when the descriptor is merged in the repository and the Workload pipeline has run with the new value');
      expect(EFFECT_NOTE[kind]).toContain('not from a file in the repository');
    }
  });

  it('names for each kind the context value today’s pipeline takes the value from, and not the other one', () => {
    expect(EFFECT_NOTE.policy_mode).toContain('agenticai/gatewayPolicyEngineMode');
    expect(EFFECT_NOTE.policy_mode).not.toContain('gaRegistryExpectedToolIds');
    expect(EFFECT_NOTE.tool_subscription).toContain('agenticai/gaRegistryExpectedToolIds');
    expect(EFFECT_NOTE.tool_subscription).not.toContain('gatewayPolicyEngineMode');
    // A kind this page does not know gets the note that names both.
    expect(effectNote('policy_mode')).toBe(EFFECT_NOTE.policy_mode);
    expect(effectNote('guardrail')).toBe(PROPOSAL_EFFECT_NOTE);
    expect(effectNote(null)).toBe(PROPOSAL_EFFECT_NOTE);
  });

  it('is said on the list, on the form, on a proposal and with its descriptor', () => {
    // The list and the form, which are about both kinds, say the sentence that names both context values, once.
    expect(listSrc.match(/\{PROPOSAL_EFFECT_NOTE\}/g)).toHaveLength(1);
    expect(formSrc.match(/\{PROPOSAL_EFFECT_NOTE\}/g)).toHaveLength(1);
    // A proposal's page says the one of its kind.
    expect(detailSrc).toContain('{effectNote(proposal.kind)}');
    expect(detailSrc).toContain('{DESCRIPTOR_IS_NOTE}');
    expect(DESCRIPTOR_IS_NOTE).toContain('It deploys nothing');
    expect(DESCRIPTOR_IS_NOTE).toContain('only when the file is merged and the Workload pipeline has run with the new value');
  });

  // The two sentences state how the blueprint's Workload pipeline works today. They are held to
  // its source where that is in the tree: a pipeline that reads the values from a file in the
  // repository makes them untrue, and fails here.
  const pipelineSource = new URL('../../../../../pipelines/workload-pipeline-stack.ts', import.meta.url);
  const appSource = new URL('../../../../../bin/agentic-ai-platform.ts', import.meta.url);
  it.skipIf(!existsSync(pipelineSource) || !existsSync(appSource))('is true of the Workload pipeline as the blueprint builds it', () => {
    const pipeline = readFileSync(pipelineSource, 'utf8');
    expect(pipeline).toContain('derived["agenticai/gatewayPolicyEngineMode"] = props.policyEngine.mode;');
    expect(pipeline).toContain('derived["agenticai/gaRegistryExpectedToolIds"] = JSON.stringify(');
    // No file of the repository feeds either value.
    for (const source of [pipeline, readFileSync(appSource, 'utf8')]) expect(source).not.toMatch(/workstreamAccessFile|expected-tool-ids-file/);
  });
});

describe('who proposes and who decides', () => {
  it('says the roles in words, from the lists the offers are decided on', () => {
    expect(rolesPhrase(['platform', 'security'])).toBe('the platform or the security role');
    expect(rolesPhrase(['approver', 'platform', 'security'])).toBe('the approver, the platform or the security role');
    expect(rolesPhrase(['platform'])).toBe('the platform role');
    expect(rolesPhrase([])).toBe('no role');
    expect(WHO_PROPOSES).toBe(
      'A change of the policy mode is proposed by the platform or the security role, a change of tool subscriptions by the developer or the platform role. The proposer must hold the tenant of the Workstream.',
    );
    expect(WHO_DECIDES).toBe(
      'A proposal is decided by a second person: whoever made it cannot approve or reject it. A change of the policy mode is decided by the platform or the security role, a change of tool subscriptions by the approver, the platform or the security role. The decider must hold the tenant of the Workstream.',
    );
  });

  it('reads the tenants the caller acts for as the registrations do', () => {
    expect(actingTenants({ registration_tenants: ['ws1', 'ws2'] })).toEqual(['ws1', 'ws2']);
    expect(actingTenants({ registration_tenants: ['*'] })).toBeNull();
    expect(actingTenants({ registration_tenants: null })).toBeNull();
    expect(actingTenants({})).toBeNull();
    expect(actingTenants({ registration_tenants: [] })).toEqual([]);
  });

  it('offers Approve and Reject to a second person who may decide this kind and holds the tenant', () => {
    expect(offeredProposalActions(PROPOSAL, DECIDER)).toEqual({ decide: true, withdraw: false, note: null });
    expect(offeredProposalActions(SUBSCRIPTION, { can_decide_proposals: true, portal_role: 'approver', registration_tenants: ['ws1'] })).toEqual({
      decide: true,
      withdraw: false,
      note: null,
    });
  });

  it('never offers the proposer a decision on their own proposal, and says that a second person must decide', () => {
    const own = { ...PROPOSAL, proposed_by_me: true };
    expect(offeredProposalActions(own, DECIDER)).toEqual({ decide: false, withdraw: true, note: OWN_PROPOSAL_NOTE });
    expect(OWN_PROPOSAL_NOTE).toBe('You made this proposal, so you cannot approve or reject it. A second person must decide.');
    // Only the boolean true marks the caller as the proposer.
    for (const value of [undefined, null, 'true', 1]) {
      expect(offeredProposalActions({ ...PROPOSAL, proposed_by_me: value as unknown as boolean }, DECIDER).decide).toBe(true);
    }
  });

  it('offers no decision without the authority, for another kind than the role decides, or for another tenant', () => {
    expect(offeredProposalActions(PROPOSAL, { can_decide_proposals: false, portal_role: 'platform' })).toEqual({ decide: false, withdraw: false, note: null });
    expect(offeredProposalActions(PROPOSAL, null)).toEqual({ decide: false, withdraw: false, note: null });
    // An approver decides tool subscriptions, and not a change of mode.
    const approver = { can_decide_proposals: true, portal_role: 'approver', registration_tenants: ['ws1'] };
    expect(offeredProposalActions(PROPOSAL, approver)).toEqual({ decide: false, withdraw: false, note: DECIDE_KIND_NOTE.policy_mode });
    expect(DECIDE_KIND_NOTE.policy_mode).toBe('A change of the policy mode is decided by the platform or the security role, which is not your role.');
    // The tenant of the Workstream is not among the caller's.
    expect(offeredProposalActions(SUBSCRIPTION, { ...approver, registration_tenants: ['ws2'] })).toEqual({ decide: false, withdraw: false, note: OTHER_TENANT_PROPOSAL_NOTE });
  });

  it('offers nothing on a proposal that no longer waits, or whose status it does not know', () => {
    for (const status of ['approved', 'descriptor', 'rejected', 'withdrawn', 'pr_opened', '']) {
      expect(offeredProposalActions({ ...PROPOSAL, status }, DECIDER)).toEqual({ decide: false, withdraw: false, note: null });
      expect(offeredProposalActions({ ...PROPOSAL, status, proposed_by_me: true }, DECIDER)).toEqual({ decide: false, withdraw: false, note: null });
    }
  });

  it('offers Withdraw to the proposer of a proposal that waits, and to nobody else', () => {
    const proposer = { can_propose: true, can_decide_proposals: false, portal_role: 'developer' };
    expect(offeredProposalActions({ ...SUBSCRIPTION, proposed_by_me: true }, proposer)).toEqual({ decide: false, withdraw: true, note: null });
    expect(offeredProposalActions(SUBSCRIPTION, proposer)).toEqual({ decide: false, withdraw: false, note: null });
    // The proposer who may no longer propose is not offered it either.
    expect(offeredProposalActions({ ...SUBSCRIPTION, proposed_by_me: true }, { can_propose: false })).toEqual({ decide: false, withdraw: false, note: null });
    expect(WITHDRAW_NOTE).toContain('Nothing is changed by it');
    // A decision and a withdrawal are never offered to the same caller.
    for (const mine of [true, false]) {
      const offered = offeredProposalActions({ ...PROPOSAL, proposed_by_me: mine }, DECIDER);
      expect(offered.decide && offered.withdraw).toBe(false);
    }
  });
});

describe('the reason of a proposal and of a decision', () => {
  it('asks for 10 to 500 characters, as the API does', () => {
    expect([REASON_MIN, REASON_MAX]).toEqual([10, 500]);
    expect(reasonError('')).toBe('A reason is required.');
    expect(reasonError('   ')).toBe('A reason is required.');
    expect(reasonError('too short')).toBe('Give a reason of at least 10 characters.');
    expect(reasonError('x'.repeat(501))).toBe('The reason must be 500 characters or fewer.');
    // The twins: the shortest and the longest reason that pass, counted without the blanks around them.
    expect(reasonError('ten chars!')).toBeNull();
    expect(reasonError(`  ${'x'.repeat(500)}  `)).toBeNull();
  });
});

describe('the Workstreams a proposal can be made for', () => {
  const cells = [
    { tenant_id: 'ws2', agent_id: 'claims', agent_ref: 'Rec0000000B1', environment: 'nonprod' },
    { tenant_id: 'ws1', agent_id: 'orders-assistant', agent_ref: 'Rec0000000A1', environment: 'nonprod' },
    { tenant_id: 'ws1', agent_id: 'orders-assistant', agent_ref: 'Rec0000000A2', environment: 'prod' },
    { tenant_id: 'ws1', agent_id: 'returns-helper', agent_ref: null, environment: 'nonprod' },
    { tenant_id: '', agent_id: 'orphan', agent_ref: null, environment: 'nonprod' },
  ];
  const list = workstreamsOf(cells as never);

  it('lists each Workstream once, with the environments of its cells and the agents they link to', () => {
    expect(list.map(workstreamKey)).toEqual(['ws1/orders-assistant', 'ws1/returns-helper', 'ws2/claims']);
    expect(list[0]).toEqual({ tenantId: 'ws1', agentId: 'orders-assistant', agentRefs: ['Rec0000000A1', 'Rec0000000A2'], environments: ['nonprod', 'prod'] });
    expect(workstreamsOf(null)).toEqual([]);
    expect(workstreamOf('ws1/orders-assistant')).toEqual({ tenantId: 'ws1', agentId: 'orders-assistant' });
    for (const key of ['', 'ws1', 'ws1/', '/a', 'a/b/c']) expect(workstreamOf(key)).toBeNull();
  });

  it('starts with the Workstream of the agent the person came from', () => {
    expect(initialWorkstream(list, { agentRef: 'Rec0000000A2', tenantId: 'ws1' })).toBe('ws1/orders-assistant');
    expect(initialWorkstream(list, { agentRef: 'Rec0000000B1' })).toBe('ws2/claims');
  });

  it('starts with the only Workstream of the tenant the person came from, and with none when the tenant has several', () => {
    expect(initialWorkstream(list, { tenantId: 'ws2', gatewayId: 'gw-9' })).toBe('ws2/claims');
    expect(initialWorkstream(list, { tenantId: 'ws1' })).toBe('');
    // An agent the cells do not link to does not single out a Workstream of another tenant.
    expect(initialWorkstream(list, { agentRef: 'RecUnknown', tenantId: 'ws9' })).toBe('');
    expect(initialWorkstream(list)).toBe('');
    expect(initialWorkstream([list[2]])).toBe('ws2/claims');
  });
});

describe('the Tool Gateways and the tools the form shows', () => {
  const gateways = [
    gateway({ id: 'gw-1', name: 'ws1-nonprod', cedar_enforcement_mode: 'log_only', available_tools: [{ name: 'echo', input_schema: {}, tool_id: 'tool-echo' }, { name: 'raw', input_schema: {} }] }),
    gateway({ id: 'gw-2', name: 'ws1-prod', cedar_enforcement_mode: 'enforce', environment: 'prod', available_tools: [{ name: 'echo', input_schema: {}, tool_id: 'tool-echo' }, { name: 'search', input_schema: {}, tool_id: 'tool-search' }] }),
    gateway({ id: 'gw-3', name: 'ws2-nonprod', tenant_id: 'ws2', cedar_enforcement_mode: 'none', available_tools: [{ name: 'other', input_schema: {}, tool_id: 'tool-other' }] }),
    gateway({ id: 'gw-4', name: 'detected-only', reader_status: 'none', cedar_enforcement_mode: 'unknown' }),
    gateway({ id: 'gw-5', name: 'reference', reference: true, available_tools: [{ name: 'ref', input_schema: {}, tool_id: 'tool-ref' }] }),
    gateway({ id: 'rt-1', name: 'a runtime', kind: 'runtime' }),
  ];

  it('lists the gateways of the tenant that a reader read, with their mode, and no other', () => {
    expect(tenantGateways(gateways, 'ws1')).toEqual([
      { id: 'gw-1', name: 'ws1-nonprod', mode: 'log_only', environment: 'nonprod' },
      { id: 'gw-2', name: 'ws1-prod', mode: 'enforce', environment: 'prod' },
    ]);
    expect(tenantGateways(gateways, 'ws2')).toEqual([{ id: 'gw-3', name: 'ws2-nonprod', mode: 'none', environment: 'nonprod' }]);
    expect(tenantGateways(gateways, '')).toEqual([]);
    expect(tenantGateways(null, 'ws1')).toEqual([]);
  });

  it('warns when no gateway of the tenant is in the mode the proposal starts from, and not when one is', () => {
    const ws1 = tenantGateways(gateways, 'ws1');
    expect(modeMismatch('promote', ws1)).toBeNull();
    expect(modeMismatch('demote', ws1)).toBeNull();
    const ws2 = tenantGateways(gateways, 'ws2');
    expect(modeMismatch('promote', ws2)).toBe(
      'No Tool Gateway of this tenant is read as logging only now. The proposal is refused unless that is the mode the reader reports for the Workstream.',
    );
    expect(modeMismatch('demote', ws2)).toContain('is read as enforcing now');
    // A tenant whose gateways only log: a promotion starts from their mode, a demotion does not, and the other way round.
    const logging = [{ id: 'gw-a', name: 'a', mode: 'log_only' as const, environment: 'nonprod' }];
    const enforcing = [{ id: 'gw-b', name: 'b', mode: 'enforce' as const, environment: 'prod' }];
    expect(modeMismatch('promote', logging)).toBeNull();
    expect(modeMismatch('demote', logging)).toContain('is read as enforcing now');
    expect(modeMismatch('demote', enforcing)).toBeNull();
    expect(modeMismatch('promote', enforcing)).toContain('is read as logging only now');
    // Nothing is said before a change is chosen, or where no gateway is known.
    expect(modeMismatch('', ws2)).toBeNull();
    expect(modeMismatch('promote', [])).toBeNull();
  });

  it('starts with the change the gateway the person came from allows', () => {
    const ws1 = tenantGateways(gateways, 'ws1');
    expect(initialDirection(ws1, 'gw-1')).toBe('promote');
    expect(initialDirection(ws1, 'gw-2')).toBe('demote');
    expect(initialDirection(tenantGateways(gateways, 'ws2'), 'gw-3')).toBe('');
    expect(initialDirection(ws1, 'gw-9')).toBe('');
    expect(initialDirection(ws1, null)).toBe('');
  });

  it('starts with the kind the link asked for when the caller may propose it, else with the only one there is', () => {
    expect(initialKind('policy_mode', ['policy_mode', 'tool_subscription'])).toBe('policy_mode');
    expect(initialKind('policy_mode', ['tool_subscription'])).toBe('tool_subscription');
    expect(initialKind(null, ['policy_mode', 'tool_subscription'])).toBe('');
    expect(initialKind('guardrail', ['policy_mode', 'tool_subscription'])).toBe('');
    expect(initialKind('policy_mode', [])).toBe('');
  });

  it('offers the approved tools of the catalog to add, and no tool in another status', () => {
    const catalog: CatalogTool[] = [
      { tool_id: 'tool-search', name: 'Search', status: 'APPROVED' },
      { tool_id: 'tool-echo', name: 'Echo', status: 'approved' },
      { tool_id: 'tool-draft', name: 'Draft', status: 'DRAFT' },
      { tool_id: 'tool-old', name: 'Old', status: 'DEPRECATED' },
      { tool_id: '', name: 'No id', status: 'APPROVED' },
    ];
    expect(approvedTools(catalog)).toEqual([
      { toolId: 'tool-echo', name: 'Echo' },
      { toolId: 'tool-search', name: 'Search' },
    ]);
    expect(approvedTools(null)).toEqual([]);
  });

  it('offers to remove the catalog tools the gateways of the tenant serve now, each once', () => {
    expect(servedTools(gateways, 'ws1')).toEqual([
      { toolId: 'tool-echo', name: 'echo' },
      { toolId: 'tool-search', name: 'search' },
    ]);
    // Not a tool of another tenant's gateway, of a reference, or one with no catalog record.
    expect(servedTools(gateways, 'ws2')).toEqual([{ toolId: 'tool-other', name: 'other' }]);
    expect(servedTools(gateways, '')).toEqual([]);
  });
});

describe('the form', () => {
  const mode: ProposalDraft = { ...EMPTY_PROPOSAL, kind: 'policy_mode', workstream: 'ws1/orders-assistant', direction: 'promote', reason: REASON };
  const tools: ProposalDraft = { ...EMPTY_PROPOSAL, kind: 'tool_subscription', workstream: 'ws1/orders-assistant', add: ['tool-echo'], remove: ['tool-old'], reason: REASON };

  it('accepts a complete change of mode and a complete change of subscriptions', () => {
    expect(validateProposal(mode)).toEqual({});
    expect(validateProposal(tools)).toEqual({});
    expect(validateProposal({ ...tools, remove: [] })).toEqual({});
    expect(validateProposal({ ...tools, add: [] })).toEqual({});
  });

  it('names each thing that is missing', () => {
    expect(validateProposal(EMPTY_PROPOSAL)).toEqual({
      kind: 'Choose what to change.',
      workstream: 'Choose the Workstream the change is for.',
      reason: 'A reason is required.',
    });
    expect(validateProposal({ ...mode, direction: '' })).toEqual({ direction: 'Choose the change of mode.' });
    expect(validateProposal({ ...tools, add: [], remove: [] })).toEqual({ tools: 'Choose at least one tool to add or to remove.' });
    expect(validateProposal({ ...mode, reason: 'short' })).toEqual({ reason: 'Give a reason of at least 10 characters.' });
    expect(validateProposal({ ...mode, workstream: 'ws1' })).toEqual({ workstream: 'Choose the Workstream the change is for.' });
  });

  it('refuses a tool id that is not one, and a tool that is added and removed at once', () => {
    expect(validateProposal({ ...tools, add: ['Tool Echo'] })).toEqual({ tools: 'One of the tool ids is not a valid tool id.' });
    expect(validateProposal({ ...tools, add: ['tool-echo', 'tool-old'] })).toEqual({ tools: 'A tool cannot be added and removed in one proposal: tool-old.' });
  });

  it('sends a change of mode as from and to, and the acknowledgement only when it was given with a promotion', () => {
    expect(proposalInput(mode)).toEqual({ tenant_id: 'ws1', agent_id: 'orders-assistant', kind: 'policy_mode', change: { from: 'LOG_ONLY', to: 'ENFORCE' }, reason: REASON });
    expect(proposalInput({ ...mode, acknowledgeDenies: true })).toEqual({
      tenant_id: 'ws1',
      agent_id: 'orders-assistant',
      kind: 'policy_mode',
      change: { from: 'LOG_ONLY', to: 'ENFORCE' },
      reason: REASON,
      acknowledge_denies: true,
    });
    // A demotion needs no check, so it never carries the acknowledgement.
    expect(proposalInput({ ...mode, direction: 'demote', acknowledgeDenies: true })).toEqual({
      tenant_id: 'ws1',
      agent_id: 'orders-assistant',
      kind: 'policy_mode',
      change: { from: 'ENFORCE', to: 'LOG_ONLY' },
      reason: REASON,
    });
  });

  it('sends a change of subscriptions as the two lists, each id once and sorted, and nothing of the other kind', () => {
    expect(proposalInput({ ...tools, add: ['tool-search', 'tool-echo', 'tool-echo'], direction: 'promote', acknowledgeDenies: true, reason: `  ${REASON}  ` })).toEqual({
      tenant_id: 'ws1',
      agent_id: 'orders-assistant',
      kind: 'tool_subscription',
      change: { add: ['tool-echo', 'tool-search'], remove: ['tool-old'] },
      reason: REASON,
    });
  });

  it('builds nothing from a form that is not complete, so no change is sent that was not chosen', () => {
    expect(proposalInput(EMPTY_PROPOSAL)).toBeNull();
    expect(proposalInput({ ...mode, direction: '' })).toBeNull();
    expect(proposalInput({ ...mode, reason: 'short' })).toBeNull();
    expect(proposalInput({ ...tools, add: [], remove: [] })).toBeNull();
    expect(proposalInput({ ...mode, workstream: '' })).toBeNull();
  });

  it('ties the API’s validation errors to the fields of the form, and keeps what names none', () => {
    expect(
      proposalServerErrors([
        { loc: ['body', 'reason'], msg: 'String should have at least 10 characters' },
        { loc: ['body', 'change', 'add', 0], msg: 'tool-x is not an approved tool' },
        { loc: ['body', 'change', 'from'], msg: 'the mode is ENFORCE now' },
        { loc: ['body', 'tenant_id'], msg: 'unknown tenant' },
        { loc: ['body', 'kind'], msg: 'unknown kind' },
        { loc: ['body', 'surprise'], msg: 'Extra inputs are not permitted' },
        { loc: ['body', 'reason'], msg: 'a second message for the same field' },
        null,
        { loc: ['body'], msg: '' },
      ]),
    ).toEqual({
      reason: 'String should have at least 10 characters',
      tools: 'tool-x is not an approved tool',
      direction: 'the mode is ENFORCE now',
      workstream: 'unknown tenant',
      kind: 'unknown kind',
      other: ['Extra inputs are not permitted'],
    });
    expect(proposalServerErrors('not a list')).toEqual({ other: [] });
  });

  it('says what the acknowledgement is for, and that the API runs the check itself', () => {
    expect(ACKNOWLEDGE_HINT).toContain('without it the proposal is then refused');
    expect(ACKNOWLEDGE_HINT).toContain('A check that finds no traffic, or that cannot be read, is refused either way.');
    expect(ACKNOWLEDGE_HINT).toContain('The API runs the check itself when the proposal is made and again when it is decided.');
    // The promotion check of each gateway of the tenant that only logs is drawn beside the choice.
    expect(formSrc).toContain('<PromotionCheckCard key={gateway.id} gatewayId={gateway.id} headingId={`proposal-check-${gateway.id}`} subject={gateway.name} />');
    expect(formSrc).toContain("{draft.direction === 'promote' && (");
  });
});

describe('the promotion check stored with a proposal', () => {
  it('is worded like the check on the gateway’s page, with its counts and its reference', () => {
    const view = checkView({ verdict: 'would_deny', totals: { allow: 40, deny: 3, no_determining_policy: 3, mismatch_errors: 0 }, check_sha256: SHA, acknowledged: true });
    expect(view?.verdict.heading).toBe('Some calls would have been denied');
    expect(view?.totals.map((row) => [row.label, row.value, row.alarming])).toEqual([
      ['Allow decisions', '40', false],
      ['Deny decisions', '3', true],
      ['Denied because no policy applies', '3', true],
      ['Requests a policy could not evaluate', '0', false],
    ]);
    expect(view?.acknowledged).toBe(true);
    expect(view?.reference).toBe(SHA.slice(0, 12));
    expect(ACKNOWLEDGED_NOTE).toBe('The proposer acknowledged the calls that would have been denied.');
  });

  it('shows a count the API did not send as not known, a verdict it does not know as not known, and nothing for no check', () => {
    const view = checkView({ verdict: 'fine' });
    expect(view?.verdict.heading).toBe('Result not known');
    expect(view?.totals.every((row) => row.value === 'Not known' && !row.alarming)).toBe(true);
    expect(view?.acknowledged).toBe(false);
    expect(view?.reference).toBeNull();
    expect(checkView(null)).toBeNull();
    expect(checkView(undefined)).toBeNull();
  });
});

describe('the change descriptor of an approved proposal', () => {
  const descriptor = { schema: 'agenticai.change-descriptor/1.0', proposal_id: 'p-0001', kind: 'policy_mode', change: { from: 'LOG_ONLY', to: 'ENFORCE' }, sha256: SHA };
  const REPOSITORY: OnboardingRepository = { provider: 'github', webUrl: 'https://github.example.com/example-org/agent-onboarding', branch: 'main', pathTemplate: 'onboarding/{tenantId}/{agentId}.json' };

  it('is the API’s document, unchanged, as indented JSON with a final newline', () => {
    const file = descriptorFile(PROPOSAL, descriptor);
    expect(file?.json).toBe(`${JSON.stringify(descriptor, null, 2)}\n`);
    expect(JSON.parse(file?.json ?? '')).toEqual(descriptor);
    expect(file?.reference).toBe(SHA.slice(0, 12));
  });

  it('goes where the API says, when it names a plain relative path', () => {
    const file = descriptorFile(PROPOSAL, { ...descriptor, path: 'changes/ws1/orders-assistant/policy-mode-p-0001.json' });
    expect(file?.path).toBe('changes/ws1/orders-assistant/policy-mode-p-0001.json');
    expect(file?.filename).toBe('policy-mode-p-0001.json');
  });

  it('goes to a path of its own making when the API names none, or one that could leave the repository’s tree', () => {
    expect(defaultDescriptorPath(PROPOSAL)).toBe('changes/ws1/orders-assistant/p-0001.json');
    for (const path of [undefined, null, '', '/etc/passwd', '../outside.json', 'a/../b.json', 'a//b.json', 'a b.json', 'https://example.com/x.json', 'x'.repeat(MAX_DESCRIPTOR_PATH + 1), 7]) {
      const file = descriptorFile(PROPOSAL, { ...descriptor, path: path as never });
      expect(file?.path).toBe('changes/ws1/orders-assistant/p-0001.json');
      expect(file?.filename).toBe('p-0001.json');
    }
    // What the proposal names is reduced to plain path segments too.
    expect(defaultDescriptorPath({ proposal_id: '../p 1', tenant_id: 'ws/1', agent_id: null })).toBe('changes/ws-1/agent/p-1.json');
  });

  it('has no file for a proposal the API sent no descriptor for', () => {
    for (const none of [null, undefined, {}, [] as never, 'text' as never]) expect(descriptorFile(PROPOSAL, none)).toBeNull();
    expect(descriptorFile(PROPOSAL, { ...descriptor, sha256: 'not a hash' })?.reference).toBeNull();
    expect(shortSha256(SHA)).toBe(SHA.slice(0, 12));
    expect(shortSha256('abc')).toBeNull();
  });

  it('builds the link to the repository’s own new-file page, with the path and the content filled in', () => {
    const file = descriptorFile(PROPOSAL, descriptor)!;
    const link = descriptorLink(REPOSITORY, file);
    expect(link.gap).toBeNull();
    const url = new URL(link.url ?? '');
    expect(`${url.origin}${url.pathname}`).toBe('https://github.example.com/example-org/agent-onboarding/new/main');
    expect(url.searchParams.get('filename')).toBe('changes/ws1/orders-assistant/p-0001.json');
    expect(url.searchParams.get('value')).toBe(file.json);
    expect(descriptorLinkNote(link.gap)).toBeNull();
  });

  it('offers no link without a repository, and says to download the descriptor', () => {
    const file = descriptorFile(PROPOSAL, descriptor)!;
    expect(descriptorLink(null, file)).toEqual({ url: null, gap: 'no_repository' });
    expect(descriptorLink(undefined, file)).toEqual({ url: null, gap: 'no_repository' });
    expect(descriptorLinkNote('no_repository')).toBe(DESCRIPTOR_LINK_NOTE.no_repository);
    expect(DESCRIPTOR_LINK_NOTE.no_repository).toContain('Download the descriptor and open a pull request with it');
  });

  it('says why a repository the deployment names cannot be used, in the words of the configuration', () => {
    const note = descriptorLinkNote('no_repository', ['onboardingRepository.webUrl: must be an https URL without credentials, query or fragment.']);
    expect(note).toBe(
      'This deployment names a repository, but its configuration cannot be used, so no pre-filled link is offered. onboardingRepository.webUrl: must be an https URL without credentials, query or fragment. Download the descriptor and open a pull request with it in the repository your Platform team names.',
    );
    expect(descriptorLinkNote('no_repository', ['  ', ''])).toBe(DESCRIPTOR_LINK_NOTE.no_repository);
  });

  it('offers no link for a descriptor that would make the address too long, and says to add it by hand', () => {
    const big = descriptorFile(PROPOSAL, { ...descriptor, notes: 'x'.repeat(MAX_PULL_REQUEST_URL_LENGTH) })!;
    expect(descriptorLink(REPOSITORY, big)).toEqual({ url: null, gap: 'too_long' });
    expect(descriptorLinkNote('too_long', ['a problem that is not about length'])).toBe(DESCRIPTOR_LINK_NOTE.too_long);
  });

  it('says with the link that the person opens the pull request, and the portal none', () => {
    expect(DESCRIPTOR_LINK_HINT).toContain('You are signed in there as yourself');
    expect(DESCRIPTOR_LINK_HINT).toContain('The portal holds no repository credential and opens no pull request.');
    expect(detailSrc).toContain('<a href={link.url} target="_blank" rel="noopener noreferrer" className={SECONDARY}>');
    expect(detailSrc).toContain("saveFile(new Blob([file.json], { type: 'application/json' }), file.filename)");
    // The descriptor is offered on an approved proposal only.
    expect(detailSrc).toContain("{state === 'approved' && <Descriptor proposal={proposal} descriptor={descriptor} />}");
  });
});

describe('history and what a decision made true', () => {
  const event = (over: Partial<AuditEvent>): AuditEvent => ({
    event_id: 'e1',
    request_id: 'r1',
    at: '2026-11-30T03:00:00Z',
    phase: 'result',
    action: 'propose',
    outcome: 'allowed',
    reason: REASON,
    actor_label: 'dana@example.com',
    actor_role: 'security',
    ...over,
  });

  it('lists one row per action: the result, or an intent whose result never arrived', () => {
    const rows = proposalHistoryRows([
      event({ event_id: 'e4', request_id: 'r3', action: 'approve', phase: 'intent' }),
      event({ event_id: 'e3', request_id: 'r2', action: 'approve', phase: 'result', outcome: 'denied', reason: 'the proposer cannot decide (PRO-03-N)' }),
      event({ event_id: 'e2', request_id: 'r1', phase: 'result' }),
      event({ event_id: 'e1', request_id: 'r1', phase: 'intent' }),
    ]);
    expect(rows.map((row) => [row.key, row.action, row.outcome])).toEqual([
      ['e4', 'approve', 'incomplete'],
      ['e3', 'approve', 'denied'],
      ['e2', 'propose', 'allowed'],
    ]);
    expect(proposalHistoryRows(null)).toEqual([]);
    expect(proposalActionLabel('propose')).toBe('Propose');
    expect(proposalActionLabel('withdraw')).toBe('Withdraw');
    // The audit trail's own names of the actions, as the release approval reads them, are worded too.
    expect(proposalActionLabel('proposal_approve')).toBe('Approve');
    expect(proposalActionLabel('proposal_reject')).toBe('Reject');
    expect(proposalActionLabel('proposal_withdraw')).toBe('Withdraw');
    expect(proposalActionLabel('proposal_create')).toBe('Propose');
    // A word the page does not know is shown as recorded.
    expect(proposalActionLabel('proposal_publish')).toBe('proposal_publish');
    expect(proposalActionLabel('release_approve')).toBe('release_approve');
  });

  it('claims an approval, a rejection or a withdrawal only when the API’s answer says so', () => {
    expect(decisionMessage('approve', 'descriptor')).toContain('The proposal is approved.');
    expect(decisionMessage('approve', 'approved')).toContain('nothing is changed until it is merged and the pipeline has run');
    expect(decisionMessage('reject', 'rejected')).toBe('The proposal is rejected. Nothing was changed.');
    expect(decisionMessage('withdraw', 'withdrawn')).toBe('The proposal is withdrawn. Nothing was changed.');
    // An answer that says something else is reported as it is.
    expect(decisionMessage('approve', 'publish_failed')).toBe('The request was sent. The API answered with the status publish_failed.');
    expect(decisionMessage('approve', 'rejected')).toBe('The request was sent. The API answered with the status rejected.');
    expect(decisionMessage('reject', null)).toBe('The request was sent. The API did not say what the proposal’s status is now.');
  });

  it('shows what a decision made here answered while the proposal, read again, still says that it waits', () => {
    expect(settledStatus('proposed', 'descriptor')).toBe('approved');
    expect(settledStatus('proposed', 'rejected')).toBe('rejected');
    expect(settledStatus('proposed', 'withdrawn')).toBe('withdrawn');
    // The API's later word wins, and an answer that settles nothing changes nothing.
    expect(settledStatus('rejected', 'approved')).toBe('rejected');
    expect(settledStatus('proposed', 'publish_failed')).toBe('proposed');
    expect(settledStatus('proposed', null)).toBe('proposed');
    expect(settledStatus(null, null)).toBe('');
    expect(detailSrc).toContain('const offered = offeredProposalActions({ ...proposal, status: shownStatus }, user);');
  });
});

describe('the screens', () => {
  it('filter the list in the browser, on the status as this page reads it', () => {
    expect(listSrc).toContain('proposalsApi.list()');
    expect(listSrc).toContain("const rows = state === 'all' ? all : all.filter((p) => proposalState(p.status) === state);");
  });

  it('say that proposals are not available against an API that does not serve them, and show any other failure as one', () => {
    expect(listSrc).toContain('{isRouteNotServed(cause) ? (');
    expect(listSrc).toContain('<ErrorCard title="Couldn’t load the proposals" message={error} onRetry={reload} />');
    expect(detailSrc).toContain('if (isNotFound(cause)) {');
    expect(detailSrc).toContain('This proposal was not found.');
  });

  it('never draw an answer that is not a list as an empty list', () => {
    expect(listSrc).toContain('const unreadable = data !== null && !Array.isArray(data);');
    expect(listSrc).toContain('<ErrorCard title="Couldn’t read the proposals" message={PROPOSALS_UNREADABLE} onRetry={reload} />');
    expect(PROPOSALS_UNREADABLE).toContain('That is not the same as no proposal.');
    expect(PROPOSALS_NOT_SERVED.body).toBe('The API of this deployment does not serve change proposals.');
  });

  it('offer the form only to a caller who may propose, and say who may', () => {
    expect(listSrc).toContain('{mayPropose(user) && (');
    expect(formSrc).toContain('{kinds.length === 0 ? (');
    expect(formSrc).toContain('Proposing a change needs the authority to propose, which you do not hold. ${WHO_PROPOSES}');
  });

  it('say on a proposal that waits who decides it, to every reader, and not on one that no longer waits', () => {
    // A proposer who holds no authority to decide gets no note of their own: the page's sentence tells them.
    expect(offeredProposalActions({ ...SUBSCRIPTION, proposed_by_me: true }, { can_propose: true, portal_role: 'developer' }).note).toBeNull();
    expect(detailSrc).toContain("{state === 'proposed' && !offered.decide && <p className=\"text-sm text-slate-600\">{WHO_DECIDES}</p>}");
    // Twin: a decider reads the same sentence once, with the decision.
    expect(detailSrc).toContain('<p className="text-sm text-slate-600 mt-1">{WHO_DECIDES}</p>');
    expect([...detailSrc.matchAll(/\{WHO_DECIDES\}/g)]).toHaveLength(2);
    // The state the sentence is tied to is the one the page shows, after a decision made here.
    expect(detailSrc).toContain('const state = proposalState(shownStatus);');
    expect(listSrc).toContain('{WHO_DECIDES}');
    expect(formSrc).toContain('{WHO_DECIDES}');
  });

  it('make one write each, through the proposals client, and none anywhere else', () => {
    expect([...formSrc.matchAll(/proposalsApi\.(\w+)\(/g)].map((m) => m[1])).toEqual(['create']);
    expect(detailSrc).toContain('const answer = await proposalsApi[action](id, reason.trim());');
    expect([...detailSrc.matchAll(/proposalsApi\.(\w+)\(/g)].map((m) => m[1])).toEqual(['get']);
    expect([...listSrc.matchAll(/proposalsApi\.(\w+)\(/g)].map((m) => m[1])).toEqual(['list']);
    for (const source of [formSrc, detailSrc, listSrc]) expect(source).not.toMatch(/client\.(post|put|delete)|fetch\(/);
  });
});
