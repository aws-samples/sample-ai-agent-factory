// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import client, { ApiRequestError, isRouteNotServed } from '../api/client';
import { refusedHeading, saidByApi } from './decisionRules';
import { FORBIDDEN_TITLE, classifyFailure, type ActionFailure, type AuditEvent } from './registrationsClient';

/**
 * Change proposals: one person proposes a change of a Workstream's policy mode or of its tool
 * subscriptions (and may withdraw it), and a second person approves or rejects it. Like the other action clients,
 * this module is reachable only through screens the application loads when the feature is on
 * (`features.governedActions` and `features.changeProposals`).
 *
 * A proposal changes nothing that is deployed, and neither does its approval: an approved
 * proposal yields a change descriptor, a JSON document. The portal holds no repository
 * credential, opens no pull request and never calls a repository. The descriptor takes effect
 * only when a person merges it and the Workload pipeline has run with the new value.
 *
 * The API's contract is `../api/PROPOSALS_CONTRACT.md`. A test holds the shapes below to the
 * API's models and to the answers the API's own suite records.
 */

/** What a proposal changes. `from` and `to` for a policy mode; `add` and `remove` for tool subscriptions. */
export interface ProposalChange {
  /** The policy mode the Workstream's Tool Gateways are in now, as the reader reports it: `LOG_ONLY` or `ENFORCE`. */
  from?: string | null;
  /** The policy mode proposed: `ENFORCE` or `LOG_ONLY`. */
  to?: string | null;
  /** Tool ids to subscribe to. Each must be an approved record of the tools catalog. */
  add?: string[] | null;
  /** Tool ids to drop. Each must be served by a Tool Gateway of the Workstream now. */
  remove?: string[] | null;
}

/** The four counts of a promotion check. A count the API did not send is not known, never 0. */
export interface ProposalCheckTotals {
  allow?: number | null;
  deny?: number | null;
  no_determining_policy?: number | null;
  mismatch_errors?: number | null;
}

/** The promotion check of one Tool Gateway of the Workstream, as a proposal's check holds it. */
export interface ProposalCheckGateway {
  gateway_id?: string | null;
  gateway_name?: string | null;
  environment?: string | null;
  /** `clean`, `would_deny`, `no_traffic` or `not_readable`. Another word is shown as not known. */
  verdict?: string | null;
  totals?: ProposalCheckTotals | null;
  check_sha256?: string | null;
  /** Short, safe notes about gaps in this gateway's check. */
  warnings?: string[] | null;
}

/**
 * The promotion check as the API ran it when a promotion was proposed, and again when it was
 * approved, over every Tool Gateway of the Workstream. Stored with the proposal, so that a
 * decider reads the counts the proposer saw.
 */
export interface ProposalCheck {
  /** Of the gateways' verdicts the one that says least: `clean`, `would_deny`, `no_traffic` or `not_readable`. Another word is shown as not known. */
  verdict?: string | null;
  totals?: ProposalCheckTotals | null;
  window?: { from?: string | null; to?: string | null; days?: number | null } | null;
  /** The check of each Tool Gateway of the Workstream: which gateway a verdict is about. */
  gateways?: ProposalCheckGateway[] | null;
  /** Hash of the check, so two people can tell they read the same one. */
  check_sha256?: string | null;
  /** True when the proposer acknowledged the calls that would have been denied. */
  acknowledged?: boolean | null;
}

/**
 * The change descriptor of an approved proposal: a JSON document, downloaded as it was sent.
 * Only the two fields below are read by the page; everything else is the API's.
 */
export interface ChangeDescriptor {
  /** Where the descriptor goes in the repository, as a relative path. The page builds one when the API names none. */
  path?: string | null;
  /** Identifies exactly this descriptor. */
  sha256?: string | null;
  [field: string]: unknown;
}

/** One row of `GET /proposals`, and `GET /proposals/{id}`. */
export interface Proposal {
  proposal_id: string;
  /** The Workstream the change is for: its tenant and its agent id in the cell configuration. */
  tenant_id?: string | null;
  agent_id?: string | null;
  /** `policy_mode` or `tool_subscription`. Another word is shown as recorded. */
  kind: string;
  change?: ProposalChange | null;
  /** `proposed` (waiting for a decision), `approved`, `rejected` or `withdrawn`. Another word is shown as recorded. */
  status: string;
  /** The proposer's reason. */
  reason?: string | null;
  proposed_by_label?: string | null;
  proposed_by_role?: string | null;
  proposed_at?: string | null;
  /** True when the caller made this proposal and so may not decide it. */
  proposed_by_me?: boolean;
  decided_by_label?: string | null;
  decided_by_role?: string | null;
  decided_at?: string | null;
  decision_reason?: string | null;
  /** Set once the proposal is withdrawn. Only the person who made it can take it back. */
  withdrawn_at?: string | null;
  withdrawal_reason?: string | null;
  /** A promotion to `ENFORCE`: the promotion check as it stood when the proposal was made. Null for every other proposal, and in a row of the list. */
  check?: ProposalCheck | null;
  /** The same check as it stood when the proposal was approved. Null until then, and in a row of the list. */
  decision_check?: ProposalCheck | null;
  /** The change descriptor. Null until the proposal is approved, and in a row of the list. */
  descriptor?: ChangeDescriptor | null;
  /** `GET /proposals/{id}` only: the audit trail of the proposal, newest first. */
  events?: AuditEvent[] | null;
  /** True when the history holds older events than the ones listed. */
  events_truncated?: boolean;
}

/** The body of `POST /proposals`. A field that is not set is not sent. */
export interface ProposalInput {
  tenant_id: string;
  agent_id: string;
  kind: string;
  change: ProposalChange;
  /** 10 to 500 characters. */
  reason: string;
  /** Sent, as `true`, only when the proposer acknowledges calls that would have been denied. */
  acknowledge_denies?: boolean;
}

/** The answer to `POST /proposals` (201). */
export interface ProposalCreated {
  /** `proposal_create`. */
  action?: string | null;
  outcome?: string | null;
  proposal_id: string;
  status?: string | null;
  tenant_id?: string | null;
  agent_id?: string | null;
  kind?: string | null;
  /** What a proposal is and where the pipeline takes the value from today, in the API's words. The pages say it in their own. */
  note?: string | null;
  request_id?: string | null;
  /** False when the proposal was recorded but its result could not be written to the audit trail. */
  audit_complete?: boolean;
}

/** The answer to an approve, a reject or a withdrawal. */
export interface ProposalDecision {
  /** `proposal_approve`, `proposal_reject` or `proposal_withdraw`. */
  action?: string | null;
  outcome?: string | null;
  proposal_id?: string | null;
  /** `approved` after an approval, `rejected` after a rejection, `withdrawn` after a withdrawal. Another word is shown as recorded. */
  status?: string | null;
  /** The person's reason, as it was recorded. */
  reason?: string | null;
  /** After an approval: the change descriptor. */
  descriptor?: ChangeDescriptor | null;
  /** After an approval: that nothing that is deployed was changed, in the API's words. The page says it in its own. */
  note?: string | null;
  request_id?: string | null;
  audit_complete?: boolean;
}

export interface ProposalFilters {
  status?: string;
  tenant_id?: string;
  agent_id?: string;
}

/** `GET /proposals`: the rows, and whether the API says that it left proposals out. */
export interface ProposalList {
  /** The rows as sent: each a proposal without its history, its checks and its descriptor. */
  proposals: Proposal[];
  /**
   * True when the API left proposals out of the answer: it holds at most 500 rows, the ones
   * that wait first, and of each Workstream the newest 100 and the older ones that wait.
   */
  truncated: boolean;
}

/**
 * The response header of a list that left proposals out, with the value `true`. Absent on a
 * list that is whole. It must be the API's own (`LIST_TRUNCATED_HEADER` in
 * `api/portal_api/mappers/proposals.py`, in lower case as a browser gives it); a test holds
 * the two equal.
 */
export const LIST_TRUNCATED_HEADER = 'x-portal-list-truncated';

/** Whether the headers of an answer say that the list was cut. Only the word `true` says so. */
function saysTruncated(headers: unknown): boolean {
  const value = (headers as Record<string, unknown> | null | undefined)?.[LIST_TRUNCATED_HEADER];
  return typeof value === 'string' && value.trim().toLowerCase() === 'true';
}

const path = (proposalId: string, suffix = '') => `/proposals/${encodeURIComponent(proposalId)}${suffix}`;

export const proposalsApi = {
  /**
   * Answers 404 on an API that does not serve proposals, and in a deployment that does not take
   * them (`isProposalsNotServed`). A filter narrows the list and never widens it.
   */
  list: async (filters?: ProposalFilters): Promise<ProposalList> => {
    const response = await client.get<Proposal[]>('/proposals', { params: filters });
    return { proposals: response.data, truncated: saysTruncated(response.headers) };
  },
  /** Answers 404 for an unknown id and for a proposal of a tenant the caller does not read, with the same body. */
  get: async (proposalId: string): Promise<Proposal> => (await client.get<Proposal>(path(proposalId))).data,
  create: async (input: ProposalInput): Promise<ProposalCreated> => (await client.post<ProposalCreated>('/proposals', input)).data,
  /** The decision of a second person. The proposer's own request is refused. */
  approve: async (proposalId: string, reason: string): Promise<ProposalDecision> =>
    (await client.post<ProposalDecision>(path(proposalId, '/approve'), { reason })).data,
  reject: async (proposalId: string, reason: string): Promise<ProposalDecision> =>
    (await client.post<ProposalDecision>(path(proposalId, '/reject'), { reason })).data,
  /** The proposer takes their own proposal back while it waits. Nobody else's request is accepted. */
  withdraw: async (proposalId: string, reason: string): Promise<ProposalDecision> =>
    (await client.post<ProposalDecision>(path(proposalId, '/withdraw'), { reason })).data,
};

export const PROPOSAL_NOT_FOUND_TITLE = 'This proposal was not found';
/**
 * The heading of the 404 a proposal that is being made is answered with. The API answers so
 * for a Workstream that is not configured and for one of a tenant the caller does not act for,
 * with the same body: it is never about a proposal, because none exists yet.
 */
export const WORKSTREAM_NOT_FOUND_TITLE = 'This Workstream was not found, or you do not act for its tenant';

/** Said in place of the list, of a proposal and of a refusal, against an API that does not serve proposals. */
export const PROPOSALS_NOT_SERVED = {
  title: 'Change proposals are not available here',
  body: 'The API of this deployment does not serve change proposals.',
};

/**
 * The sentence every read of the API answers 404 with in a deployment that takes no proposals.
 * It must be the API's own (`NOT_ACTIVE` in `api/portal_api/mappers/proposals.py`); a test
 * holds the two equal.
 */
export const PROPOSALS_NOT_ACTIVE_DETAIL = 'Change proposals are not switched on in this deployment.';

/**
 * True for a 404 that says the API does not serve proposals at all: it has no such route, or
 * the deployment does not take proposals while this page's configuration says it does. Neither
 * is about one proposal or one Workstream, so neither is shown as "not found" or as a failure
 * to try again.
 */
export function isProposalsNotServed(err: unknown): boolean {
  return isRouteNotServed(err) || saysNotActive(err);
}

/** True for the 404 of a deployment that takes no proposals, by the API's own sentence. */
function saysNotActive(err: unknown): boolean {
  return err instanceof ApiRequestError && err.status === 404 && typeof err.detail === 'string' && err.detail.trim() === PROPOSALS_NOT_ACTIVE_DETAIL;
}

/**
 * A failed proposal request, worded like every other action, with the API's sentence shown as
 * sent.
 *
 * - 404: about a proposal for a decision or a withdrawal (the API answers it for an unknown
 *   id and for a proposal of a tenant the caller does not read, with the same body). For a
 *   proposal that is being made it is about the Workstream, and the form passes that heading
 *   (`WORKSTREAM_NOT_FOUND_TITLE`). A 404 that says proposals are not served is headed so.
 * - 403: headed as a matter of authority only where the rule is about who asks (the role,
 *   `PRO-01-N`; the tenant, `PRO-02-N`; the proposer's own proposal, `PRO-03-N`; anyone but
 *   the proposer for a withdrawal, `PRO-07-N`). A tool, a promotion check and the number of
 *   proposals that wait (`PRO-04-N`, `PRO-05-N`, `PRO-06-N`) are about what is asked, and are
 *   headed as a refusal. A 403 the API did not send (its gateway, the firewall) keeps the
 *   heading of what was asked for.
 */
export function classifyProposalFailure(err: unknown, fallback: string, notFoundTitle: string = PROPOSAL_NOT_FOUND_TITLE): ActionFailure {
  const failure = classifyFailure(err, fallback);
  if (isProposalsNotServed(err)) {
    // The API's own sentence where it sent one; a route that is not there says nothing worth showing.
    return { ...failure, kind: 'not_found', title: PROPOSALS_NOT_SERVED.title, message: saysNotActive(err) ? PROPOSALS_NOT_ACTIVE_DETAIL : PROPOSALS_NOT_SERVED.body };
  }
  if (failure.kind === 'not_found') return { ...failure, title: notFoundTitle };
  if (failure.kind === 'forbidden') {
    return { ...failure, title: refusedHeading({ message: failure.message, saidByApi: saidByApi(err), authority: FORBIDDEN_TITLE, fallback }) };
  }
  return failure;
}
