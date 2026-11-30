// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import client from '../api/client';
import { classifyFailure, type ActionFailure, type AuditEvent } from './registrationsClient';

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

/**
 * The promotion check as the API ran it when a promotion was proposed, and again when it was
 * decided. Stored with the proposal, so that a decider reads the counts the proposer saw.
 */
export interface ProposalCheck {
  /** `clean`, `would_deny`, `no_traffic`, `not_applicable` or `not_readable`. Another word is shown as not known. */
  verdict?: string | null;
  totals?: {
    allow?: number | null;
    deny?: number | null;
    no_determining_policy?: number | null;
    mismatch_errors?: number | null;
  } | null;
  window?: { from?: string | null; to?: string | null; days?: number | null } | null;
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
  /**
   * `proposed` (waiting for a decision), `approved`, `rejected` or `withdrawn`. The word
   * `descriptor` is read as approved. Another word is shown as recorded.
   */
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
  /** For a promotion to `ENFORCE`: the promotion check the API ran. Null for every other proposal. */
  check?: ProposalCheck | null;
  /** The change descriptor. Null until the proposal is approved. */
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
  proposal_id: string;
  status?: string | null;
  request_id?: string | null;
  /** False when the proposal was recorded but its result could not be written to the audit trail. */
  audit_complete?: boolean;
}

/** The answer to an approve, a reject or a withdrawal. */
export interface ProposalDecision {
  /**
   * `descriptor` or `approved` after an approval, `rejected` after a rejection, `withdrawn`
   * after a withdrawal. Another word is shown as recorded.
   */
  status?: string | null;
  /** After an approval: the change descriptor. */
  descriptor?: ChangeDescriptor | null;
  request_id?: string | null;
  audit_complete?: boolean;
}

export interface ProposalFilters {
  status?: string;
  tenant_id?: string;
  agent_id?: string;
}

const path = (proposalId: string, suffix = '') => `/proposals/${encodeURIComponent(proposalId)}${suffix}`;

export const proposalsApi = {
  /** Answers 404 on an API that does not serve proposals (`isRouteNotServed`). */
  list: async (filters?: ProposalFilters): Promise<Proposal[]> => (await client.get<Proposal[]>('/proposals', { params: filters })).data,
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
 * A failed proposal request, worded like every other action. A 404 is about a proposal here:
 * the API answers it for an unknown id and for a proposal of a tenant the caller does not
 * read, with the same body.
 */
export function classifyProposalFailure(err: unknown, fallback: string): ActionFailure {
  const failure = classifyFailure(err, fallback);
  return failure.kind === 'not_found' ? { ...failure, title: PROPOSAL_NOT_FOUND_TITLE } : failure;
}
