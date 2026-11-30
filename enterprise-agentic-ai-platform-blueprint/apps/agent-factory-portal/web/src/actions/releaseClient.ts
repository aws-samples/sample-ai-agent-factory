// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import client, { ApiRequestError } from '../api/client';
import { classifyFailure, type ActionFailure } from './registrationsClient';

/**
 * Release approval: a person's answer to the production approval of an agent's Workload
 * pipeline. Like the other action clients, this module is reachable only through a screen the
 * application loads when governed actions are on, and the two writes are offered only when
 * `features.releaseApproval` is true.
 *
 * What waits, the evidence beside it and what the caller may do about it are read with the
 * release evidence (`GET /agents/{id}/evals/runs`). The portal deploys nothing: an approval
 * lets the pipeline go on, a rejection fails the execution at the approval. The token the
 * pipeline service issues for an approval stays with the API and never reaches the browser.
 */

/** The body of an approve or a reject. A field that is not set is not sent. */
export interface ReleaseDecisionInput {
  /** The cell whose pipeline is decided on, as `pending_approval.cell` names it. Its agent id is in the path. */
  tenant_id: string;
  environment: string;
  /** The execution whose approval the person was shown. Another one waiting by now is refused (409). */
  execution_id: string;
  /** 10 to 500 characters. */
  reason: string;
  /** The evidence the person was shown (`release_evidence.evidence_sha256`). */
  evidence_sha256: string;
  /** Sent, as `true`, only when the person attests the evidence of a pipeline that has no evaluation gate. */
  evidence_attested?: boolean;
}

/** The answer to an approve or a reject the pipeline accepted. */
export interface ReleaseDecisionResult {
  /** `release_approve` or `release_reject`. */
  action?: string | null;
  /** What the pipeline was told: `Approved` or `Rejected`. */
  decision?: string | null;
  /** `allowed` when the pipeline took the answer. Another word is shown as recorded, never as done. */
  outcome?: string | null;
  /** The reference of the decision in the portal's audit trail. The summary the pipeline was given names it too. */
  request_id?: string | null;
  execution_id?: string | null;
  /** When the pipeline service took the answer. */
  decided_at?: string | null;
  /** The summary the pipeline was given. It names the request and the role, never the person. */
  summary?: string | null;
  /** False when the decision was taken but its result could not be written to the audit trail. */
  audit_complete?: boolean;
}

/** `agentId` is the Workstream's agent id of the cell (`pending_approval.cell.agent_id`), not an `Agent.id`. */
const path = (agentId: string, suffix = '') => `/agents/${encodeURIComponent(agentId)}/release${suffix}`;

export const releaseApi = {
  approve: async (agentId: string, input: ReleaseDecisionInput): Promise<ReleaseDecisionResult> =>
    (await client.post<ReleaseDecisionResult>(path(agentId, '/approve'), input)).data,
  /** Open to everyone who may decide, also where an approval would be refused. */
  reject: async (agentId: string, input: ReleaseDecisionInput): Promise<ReleaseDecisionResult> =>
    (await client.post<ReleaseDecisionResult>(path(agentId, '/reject'), input)).data,
};

export const RELEASE_CHANGED_TITLE = 'The release changed since this page read it';
export const RELEASE_NOT_FOUND_TITLE = 'This release was not found';
export const RELEASE_NOT_CONFIRMED_TITLE = 'The decision was not confirmed';
export const RELEASE_INVALID_TITLE = 'The API did not accept this decision';

/**
 * A failed release decision, worded like every other action, with the API's sentence shown as
 * sent.
 *
 * - 409: what waits is no longer what the person was shown (another execution waits, the
 *   approval was answered or has expired), or who proposed the approved changes could not be
 *   established.
 * - 404: the cell is not configured, or its pipeline belongs to a tenant the caller does not
 *   hold. The API answers both with the same body.
 * - 502: the pipeline could not be read, refused the answer, or did not say whether it took
 *   it. The sentence says which, and whether anything was decided.
 * - 422: the request was not well-formed. The page checks a decision before it sends one, so
 *   this is not expected; what the API objects to is shown with the field it names.
 */
export function classifyReleaseFailure(err: unknown, fallback: string): ActionFailure {
  const failure = classifyFailure(err, fallback);
  if (failure.kind === 'conflict') return { ...failure, title: RELEASE_CHANGED_TITLE };
  if (failure.kind === 'not_found') return { ...failure, title: RELEASE_NOT_FOUND_TITLE };
  if (err instanceof ApiRequestError && err.status === 502) return { ...failure, title: RELEASE_NOT_CONFIRMED_TITLE };
  // The fields of a registration do not apply here: the objection is shown whole, with the field's name.
  if (failure.kind === 'validation') return { ...failure, title: RELEASE_INVALID_TITLE, fieldErrors: {}, otherErrors: err instanceof Error && err.message ? [err.message] : [] };
  return failure;
}
