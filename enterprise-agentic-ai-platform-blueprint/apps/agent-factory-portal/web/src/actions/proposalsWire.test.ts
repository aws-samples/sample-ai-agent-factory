// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { describe, expect, it } from 'vitest';
import { ApiRequestError, formatApiErrorDetail } from '../api/client';
import type { ApiError } from '../types';
import { AUTHORITY_RULES, REFUSED_TITLE, refusalRule } from './decisionRules';
import {
  PROPOSALS_NOT_SERVED,
  PROPOSAL_NOT_FOUND_TITLE,
  WORKSTREAM_NOT_FOUND_TITLE,
  classifyProposalFailure,
  isProposalsNotServed,
  type Proposal,
  type ProposalCreated,
  type ProposalDecision,
} from './proposalsClient';
import proposalsClientSrc from './proposalsClient.ts?raw';
import {
  ACKNOWLEDGE_REMEDY,
  changeSummary,
  checkView,
  decisionMessage,
  descriptorFile,
  offeredProposalActions,
  proposalHistoryRows,
  proposalKind,
  proposalServerErrors,
  proposalState,
  statusView,
  withAcknowledgeRemedy,
  withdrawalView,
} from './proposalView';
import { CONFLICT_TITLE, FORBIDDEN_TITLE } from './registrationsClient';

/**
 * The proposal rules of the front end, run on what the API itself answers. The API's suite
 * holds the files of `api/tests/fixtures/wire-proposals` equal to what the application answers
 * on its test fleet: the list, a proposal in every status, the answer to a proposal that was
 * recorded and to each decision, and every refusal. They are read here as they are, when they
 * are in the tree beside the front end, so nothing is copied and nothing can go stale: an
 * answer the API changes is the answer these tests run on. The tests beside this one
 * (`proposals.test.ts`) cover every rule with answers written for it, and do not need the
 * API's files.
 */
const apiFiles = import.meta.glob('../../../api/tests/fixtures/wire-proposals/*.json', { eager: true, import: 'default' }) as Record<string, unknown>;
const answers = Object.fromEntries(Object.entries(apiFiles).map(([path, answer]) => [path.slice(path.lastIndexOf('/') + 1), answer]));
const hasApi = Object.keys(answers).length > 0;

type Wrapped<T> = { status: number; body: T };
const named = (prefix: string) => Object.entries(answers).filter(([name]) => name.startsWith(prefix));
const lists = named('proposals.') as [string, Proposal[]][];
const proposals = named('proposal.') as [string, Proposal][];
const created = named('proposal-created.') as [string, Wrapped<ProposalCreated>][];
const decisions = named('proposal-decision.') as [string, Wrapped<ProposalDecision>][];
const refusals = named('proposal-refusal.') as [string, Wrapped<ApiError>][];
const readRefusals = named('proposal-read.') as [string, Wrapped<ApiError>][];

/** A refusal as the API client hands it to a page: the status, and the body's sentence. */
function thrown(answer: Wrapped<ApiError>): ApiRequestError {
  return new ApiRequestError(formatApiErrorDetail(answer.body.detail, `Request failed with status code ${answer.status}`), answer.status, answer.body.detail, answer.body);
}

/** The fields an interface of the proposals client declares at its first level. */
function declared(name: string): string[] {
  const text = proposalsClientSrc.replace(/\/\*[\s\S]*?\*\//g, '').replace(/\/\/.*$/gm, '');
  const start = text.search(new RegExp(`\\binterface ${name} \\{`));
  if (start === -1) throw new Error(`no interface ${name}`);
  const body = text.slice(text.indexOf('{', start) + 1);
  const fields: string[] = [];
  let depth = 0;
  for (const line of body.split('\n')) {
    if (depth === 0) {
      if (/^\}/.test(line.trim())) break;
      const found = /^\s*(\w+)\??:/.exec(line);
      if (found) fields.push(found[1]);
    }
    depth += (line.match(/\{/g) ?? []).length - (line.match(/\}/g) ?? []).length;
  }
  return fields;
}

const sorted = (names: readonly string[]) => [...names].sort();

describe.skipIf(!hasApi)('the proposals the API answers', () => {
  it('are read in every file: each answers one of the things the front end reads or is refused', () => {
    for (const group of [lists, proposals, created, decisions, refusals, readRefusals]) expect(group.length).toBeGreaterThan(0);
    expect(lists.length + proposals.length + created.length + decisions.length + refusals.length + readRefusals.length).toBe(Object.keys(answers).length);
  });

  it.each(proposals)('%s: every field is one the client declares, and the status and the kind are ones the page words', (_name, proposal) => {
    expect(sorted(Object.keys(proposal))).toEqual(sorted(declared('Proposal')));
    expect(proposalState(proposal.status)).not.toBeNull();
    expect(proposalKind(proposal.kind)).not.toBeNull();
    expect(statusView(proposal.status).label).not.toBe(proposal.status);
    expect(changeSummary(proposal)).not.toContain('cannot describe');
    // Every action of its history is one the page words.
    for (const row of proposalHistoryRows(proposal.events)) expect(['propose', 'create', 'approve', 'reject', 'withdraw']).toContain(row.action.replace(/^proposal_/, ''));
  });

  it.each(lists)('%s: is a list whose rows carry the proposal and none of its large parts', (_name, list) => {
    expect(Array.isArray(list)).toBe(true);
    for (const row of list) {
      expect(sorted(Object.keys(row))).toEqual(sorted(declared('Proposal')));
      expect(proposalState(row.status)).not.toBeNull();
      expect(row.events ?? null).toBeNull();
    }
  });

  it('shows the check a promotion was made on and the one it was approved on, each with the Tool Gateway its verdict is about', () => {
    const promotion = answers['proposal.approved.promotion.json'] as Proposal;
    for (const check of [promotion.check, promotion.decision_check]) {
      const view = checkView(check);
      expect(view).not.toBeNull();
      expect(view?.verdict.heading).not.toBe('Result not known');
      expect(view?.gateways.length).toBeGreaterThan(0);
      for (const row of view?.gateways ?? []) {
        expect(row.name).not.toBe('A Tool Gateway');
        expect(row.verdict.heading).not.toBe('Result not known');
      }
      // Every field of the stored check, and of each gateway in it, is one the client declares.
      expect(sorted(Object.keys(check ?? {}))).toEqual(sorted(declared('ProposalCheck')));
      for (const gateway of check?.gateways ?? []) expect(sorted(Object.keys(gateway))).toEqual(sorted(declared('ProposalCheckGateway')));
      expect(sorted(Object.keys(check?.totals ?? {}))).toEqual(sorted(declared('ProposalCheckTotals')));
    }
  });

  it('writes the descriptor of an approved proposal as the file the API serves: its own path, and the document as sent', () => {
    const promotion = answers['proposal.approved.promotion.json'] as Proposal;
    const file = descriptorFile(promotion, promotion.descriptor);
    expect(file?.path).toBe(promotion.descriptor?.path);
    expect(file?.json).toBe(`${JSON.stringify(promotion.descriptor, null, 2)}\n`);
    expect(file?.reference).toBe(String(promotion.descriptor?.sha256).slice(0, 12));
    // The id of a proposal is opaque to the page, and the descriptor names its own place.
    expect(file?.filename.endsWith('.json')).toBe(true);
  });

  it('says of a withdrawn proposal when and why it was taken back, and of no other', () => {
    const withdrawn = answers['proposal.withdrawn.json'] as Proposal;
    expect(withdrawalView(withdrawn)).toEqual({ reason: withdrawn.withdrawal_reason, at: withdrawn.withdrawn_at });
    expect(withdrawalView(withdrawn)?.reason).not.toBe('');
    for (const [name, proposal] of proposals) if (!name.includes('withdrawn')) expect(withdrawalView(proposal)).toBeNull();
  });

  it('offers the decision on a proposal that waits to a second person, and the withdrawal to its proposer', () => {
    const decider = { can_decide_proposals: true, can_propose: true, portal_role: 'platform', registration_tenants: ['*'] };
    expect(offeredProposalActions(answers['proposal.waiting.json'] as Proposal, decider)).toMatchObject({ decide: true, withdraw: false });
    expect(offeredProposalActions(answers['proposal.waiting.proposer.json'] as Proposal, decider)).toMatchObject({ decide: false, withdraw: true });
    // A proposal that no longer waits offers neither.
    for (const [name, proposal] of proposals) {
      if (!name.includes('waiting')) expect(offeredProposalActions(proposal, decider)).toEqual({ decide: false, withdraw: false, note: null });
    }
  });
});

describe.skipIf(!hasApi)('the answers to a proposal and to a decision the API gives', () => {
  it.each(created)('%s: carries the id the page opens, and only fields the client declares', (_name, answer) => {
    expect(answer.status).toBe(201);
    expect(answer.body.proposal_id).toBeTruthy();
    expect(sorted(Object.keys(answer.body))).toEqual(sorted(declared('ProposalCreated')));
  });

  it.each(decisions)('%s: the page claims what the answer says, and only fields the client declares', (name, answer) => {
    expect(answer.status).toBe(200);
    expect(sorted(Object.keys(answer.body))).toEqual(sorted(declared('ProposalDecision')));
    const action = name.includes('rejected') ? 'reject' : name.includes('withdrawn') ? 'withdraw' : 'approve';
    expect(decisionMessage(action, answer.body.status)).not.toContain('The request was sent.');
    // An approval hands out the descriptor, and nothing else does.
    expect(descriptorFile({ proposal_id: answer.body.proposal_id ?? '' }, answer.body.descriptor) !== null).toBe(action === 'approve');
  });

  it.each(refusals)('%s: is worded by its status and its rule, with the API’s sentence as sent', (name, answer) => {
    // A proposal that is made is refused by the form, every other request by the proposal's page.
    const making = (answer.body as { action?: string }).action === 'proposal_create' || name.includes('workstream-not-found');
    const failure = classifyProposalFailure(thrown(answer), 'The request failed', making ? WORKSTREAM_NOT_FOUND_TITLE : PROPOSAL_NOT_FOUND_TITLE);
    const rule = refusalRule(typeof answer.body.detail === 'string' ? answer.body.detail : '');
    const title: Record<number, string> = {
      403: rule !== null && AUTHORITY_RULES.has(rule) ? FORBIDDEN_TITLE : REFUSED_TITLE,
      404: making ? WORKSTREAM_NOT_FOUND_TITLE : PROPOSAL_NOT_FOUND_TITLE,
      409: CONFLICT_TITLE,
      422: 'The server did not accept this record',
      502: 'The action failed part-way',
      503: 'Nothing was changed',
    };
    expect(failure.title).toBe(title[answer.status]);
    if (typeof answer.body.detail === 'string') expect(failure.message).toBe(answer.body.detail);
  });

  it('never tells a person who holds the authority that they do not: a tool, a check and a count are headed as a refusal (W5R-05)', () => {
    const heading = (name: string) => {
      const answer = answers[`proposal-refusal.${name}.json`] as Wrapped<ApiError> | undefined;
      return answer ? { status: answer.status, title: classifyProposalFailure(thrown(answer), 'The proposal could not be made').title } : null;
    };
    for (const name of ['role', 'role-of-the-kind', 'own-proposal', 'not-the-proposer']) {
      const said = heading(name);
      if (said) expect(said.title).toBe(FORBIDDEN_TITLE);
    }
    for (const name of ['tool-not-approved', 'no-traffic', 'would-deny', 'too-many', 'mode-already-proposed']) {
      const said = heading(name);
      // The API answers these 403 today. Should it answer one with another status, the heading is that status's own.
      if (said) expect(said.title).not.toBe(FORBIDDEN_TITLE);
      if (said?.status === 403) expect(said.title).toBe(REFUSED_TITLE);
    }
    // Every rule the API's refusals name is one this page sorts: about who asks, or about what is asked.
    const rules = refusals.map(([, answer]) => refusalRule(typeof answer.body.detail === 'string' ? answer.body.detail : '')).filter((rule): rule is string => rule !== null);
    expect(rules.length).toBeGreaterThan(0);
    for (const rule of rules) expect(rule).toMatch(/^PRO-0[1-8]$/);
  });

  it('gives the way to acknowledge under the refusal that asks for it, and under no other (W5R-05)', () => {
    const wouldDeny = answers['proposal-refusal.would-deny.json'] as Wrapped<ApiError>;
    expect(withAcknowledgeRemedy(classifyProposalFailure(thrown(wouldDeny), 'The proposal could not be made')).hint).toBe(ACKNOWLEDGE_REMEDY);
    for (const [name, answer] of refusals) {
      if (!name.includes('would-deny')) expect(withAcknowledgeRemedy(classifyProposalFailure(thrown(answer), 'fallback')).hint).toBeNull();
    }
  });

  it('words the 404 of a Workstream as about the Workstream, and ties a validation error to its field', () => {
    const workstream = answers['proposal-refusal.workstream-not-found.json'] as Wrapped<ApiError>;
    expect(classifyProposalFailure(thrown(workstream), 'The proposal could not be made', WORKSTREAM_NOT_FOUND_TITLE)).toMatchObject({
      kind: 'not_found',
      title: WORKSTREAM_NOT_FOUND_TITLE,
      message: 'Workstream not found',
    });
    const validation = answers['proposal-refusal.validation.json'] as Wrapped<ApiError>;
    const fields = proposalServerErrors(validation.body.detail);
    expect(Object.keys(fields).filter((key) => key !== 'other').length + fields.other.length).toBeGreaterThan(0);
  });
});

describe.skipIf(!hasApi)('the refusals of the reads the API gives', () => {
  it('reads a deployment that takes no proposals as one where they are not available (W5R-09)', () => {
    const notActive = answers['proposal-read.not-active.json'] as Wrapped<ApiError>;
    expect(notActive.status).toBe(404);
    expect(isProposalsNotServed(thrown(notActive))).toBe(true);
    expect(classifyProposalFailure(thrown(notActive), 'fallback')).toMatchObject({ title: PROPOSALS_NOT_SERVED.title, message: notActive.body.detail });
  });

  it('reads every other 404 of a read as about the proposal', () => {
    for (const [name, answer] of readRefusals) {
      if (name.includes('not-active')) continue;
      expect(answer.status).toBe(404);
      expect(isProposalsNotServed(thrown(answer))).toBe(false);
      expect(classifyProposalFailure(thrown(answer), 'fallback').title).toBe(PROPOSAL_NOT_FOUND_TITLE);
    }
  });
});
