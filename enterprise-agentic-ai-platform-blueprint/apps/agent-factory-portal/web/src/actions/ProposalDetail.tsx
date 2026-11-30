// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { isNotFound } from '../api/client';
import { saveFile } from '../components/shared/download';
import { Badge, CARD, CopyButton, ErrorCard, Field, Loading, Page, TABLE_HEAD, TD, TH, formatDate } from '../components/shared/ui';
import { useAsync } from '../components/shared/useAsync';
import { useFeatures } from '../config/features';
import { useUser } from '../contexts/UserContext';
import ActionFailurePanel from './ActionFailurePanel';
import { REASON_MAX, reasonError } from './decisionRules';
import { classifyProposalFailure, proposalsApi, type ChangeDescriptor, type Proposal, type ProposalDecision } from './proposalsClient';
import {
  ACKNOWLEDGED_NOTE,
  DESCRIPTOR_IS_NOTE,
  DESCRIPTOR_LINK_HINT,
  DIRECTIONS,
  NO_DESCRIPTOR_NOTE,
  WHO_DECIDES,
  WITHDRAW_NOTE,
  changeSummary,
  checkView,
  decisionMessage,
  descriptorFile,
  descriptorLink,
  descriptorLinkNote,
  directionOf,
  effectNote,
  kindLabel,
  offeredProposalActions,
  proposalActionLabel,
  proposalHistoryRows,
  proposalKind,
  proposalState,
  settledStatus,
  statusView,
  toolChanges,
  workstreamLabel,
} from './proposalView';
import type { ActionFailure } from './registrationsClient';
import { AUDIT_INCOMPLETE_NOTE, HISTORY_TRUNCATED_NOTE, outcomeView } from './registrationView';

const PRIMARY = 'px-3.5 py-1.5 rounded-lg bg-blue-700 text-white text-sm font-medium hover:bg-blue-800 disabled:opacity-50';
const SECONDARY = 'px-3.5 py-1.5 rounded-lg bg-white border border-slate-300 text-slate-700 text-sm font-medium hover:bg-slate-50 disabled:opacity-50';
const DANGER = 'px-3.5 py-1.5 rounded-lg bg-red-700 text-white text-sm font-medium hover:bg-red-800 disabled:opacity-50';
const APPROVE = 'px-3.5 py-1.5 rounded-lg bg-emerald-700 text-white text-sm font-medium hover:bg-emerald-800 disabled:opacity-50';

/** The heading of a failure, by what was asked for. */
const FAILED = {
  approve: 'The proposal could not be approved',
  reject: 'The proposal could not be rejected',
  withdraw: 'The proposal could not be withdrawn',
} as const;

/** The promotion check the API stored with a promotion: what the proposer, and then the decider, was shown. */
function StoredCheck({ proposal }: { proposal: Proposal }) {
  const view = checkView(proposal.check);
  if (!view) return null;
  return (
    <section aria-labelledby="proposal-check" className={`${CARD} ${view.verdict.ring} p-5`}>
      <h2 id="proposal-check" className="text-sm font-semibold text-slate-900">Promotion check stored with this proposal</h2>
      <div className="mt-2 flex items-center gap-2">
        <span className={`inline-block h-2.5 w-2.5 rounded-full ${view.verdict.dot}`} aria-hidden="true" />
        <h3 className="text-sm font-semibold text-slate-900">{view.verdict.heading}</h3>
      </div>
      <p className="text-sm text-slate-600 mt-1">{view.verdict.body}</p>
      <dl className="mt-3 grid grid-cols-2 lg:grid-cols-4 gap-3">
        {view.totals.map((row) => (
          <div key={row.label} className="rounded-lg border border-slate-200 p-3">
            <dt className="text-[11px] uppercase tracking-wide text-slate-600 font-medium">{row.label}</dt>
            <dd className={`text-lg font-semibold mt-0.5 ${row.alarming ? 'text-rose-800' : 'text-slate-900'}`}>{row.value}</dd>
          </div>
        ))}
      </dl>
      {view.acknowledged && <p className="text-sm text-amber-900 bg-amber-50 border border-amber-200 rounded-lg px-3 py-2 mt-3">{ACKNOWLEDGED_NOTE}</p>}
      <p className="text-xs text-slate-600 mt-3">
        The API runs the check when a promotion is proposed and again when it is decided. The counts name no caller.
        {view.reference && (
          <>
            {' '}Check reference: <span className="font-mono">{view.reference}</span>.
          </>
        )}
      </p>
    </section>
  );
}

/** The change descriptor of an approved proposal: the download, the pre-filled link when there is a repository, and what it is. */
function Descriptor({ proposal, descriptor }: { proposal: Proposal; descriptor: ChangeDescriptor | null | undefined }) {
  const { onboardingRepository, onboardingRepositoryProblems } = useFeatures();
  const file = descriptorFile(proposal, descriptor);
  if (!file) {
    return (
      <section aria-labelledby="proposal-descriptor" className={`${CARD} p-5`}>
        <h2 id="proposal-descriptor" className="text-sm font-semibold text-slate-900">Change descriptor</h2>
        <p className="text-sm text-slate-700 mt-1">{NO_DESCRIPTOR_NOTE}</p>
      </section>
    );
  }
  const link = descriptorLink(onboardingRepository ?? null, file);
  const linkNote = descriptorLinkNote(link.gap, onboardingRepositoryProblems);
  return (
    <section aria-labelledby="proposal-descriptor" className={`${CARD} p-5 space-y-3`}>
      <div>
        <h2 id="proposal-descriptor" className="text-sm font-semibold text-slate-900">Change descriptor</h2>
        <p className="text-sm text-slate-700 mt-1">{DESCRIPTOR_IS_NOTE}</p>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <button type="button" className={PRIMARY} onClick={() => saveFile(new Blob([file.json], { type: 'application/json' }), file.filename)}>
          Download descriptor
        </button>
        {link.url && (
          <a href={link.url} target="_blank" rel="noopener noreferrer" className={SECONDARY}>
            Open the new-file page in the repository (new tab)
          </a>
        )}
      </div>
      <p className={linkNote ? 'text-sm text-slate-700 bg-slate-100 rounded-lg px-3 py-2' : 'text-xs text-slate-600'}>{linkNote ?? DESCRIPTOR_LINK_HINT}</p>
      <div>
        <p className="text-xs font-medium text-slate-700">
          Descriptor, to add as <span className="font-mono break-all">{file.path}</span>
          {file.reference && (
            <>
              {' '}· reference <span className="font-mono">{file.reference}</span>
            </>
          )}
        </p>
        <div className="mt-1 flex items-start gap-1.5">
          <pre className="flex-1 min-w-0 text-xs font-mono bg-slate-50 border border-slate-200 rounded-lg p-3 overflow-x-auto text-slate-800 whitespace-pre-wrap break-words">{file.json}</pre>
          <CopyButton value={file.json} label="descriptor" />
        </div>
      </div>
    </section>
  );
}

function History({ proposal }: { proposal: Proposal }) {
  const rows = proposalHistoryRows(proposal.events);
  return (
    <section aria-labelledby="proposal-history">
      <h2 id="proposal-history" className="text-sm font-semibold text-slate-900 mb-2">History</h2>
      {rows.length === 0 ? (
        <div className={`${CARD} p-5 text-sm text-slate-600`}>The API listed no history entry for this proposal.</div>
      ) : (
        // Nothing in this table takes focus, so the region does: it can scroll sideways on a narrow screen.
        <div className={`${CARD} overflow-x-auto`} tabIndex={0} role="region" aria-label="History entries">
          <table className="w-full text-sm">
            <thead className={TABLE_HEAD}>
              <tr>
                <th scope="col" className={TH}>When</th>
                <th scope="col" className={TH}>Who</th>
                <th scope="col" className={TH}>Action</th>
                <th scope="col" className={TH}>Outcome</th>
                <th scope="col" className={TH}>Reason</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {rows.map((row) => {
                const outcome = outcomeView(row.outcome);
                return (
                  <tr key={row.key} className="align-top">
                    <td className={`${TD} text-slate-700 whitespace-nowrap`}>{formatDate(row.at)}</td>
                    <td className={`${TD} text-slate-700 break-words`}>
                      {row.actor || 'Not recorded'}
                      {row.role && <span className="block text-xs text-slate-600">{row.role}</span>}
                    </td>
                    <td className={`${TD} text-slate-700`}>{proposalActionLabel(row.action)}</td>
                    <td className={`${TD} whitespace-nowrap`}><Badge cls={`${outcome.cls} whitespace-nowrap`} label={outcome.label} /></td>
                    <td className={`${TD} text-slate-600 break-words`}>{row.reason || 'Not recorded'}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      {rows.length > 0 && proposal.events_truncated === true && <p className="text-xs text-slate-600 mt-2">{HISTORY_TRUNCATED_NOTE}</p>}
    </section>
  );
}

/** One proposal, by the id in the address. What an action on one proposal left on screen is not carried to another. */
export default function ProposalDetail() {
  const { id = '' } = useParams();
  return <ProposalPage key={id} id={id} />;
}

/** One proposal: what it changes, the decision a second person may take, its descriptor once approved, and its history. */
function ProposalPage({ id }: { id: string }) {
  const { user } = useUser();
  const { data: proposal, loading, error, cause, reload } = useAsync(() => proposalsApi.get(id), [id], 'Failed to load the proposal.', {
    keepPreviousOnReload: true,
  });
  const [failure, setFailure] = useState<ActionFailure | null>(null);
  const [busy, setBusy] = useState(false);
  const [reason, setReason] = useState('');
  const [reasonProblem, setReasonProblem] = useState('');
  const [message, setMessage] = useState<string | null>(null);
  const [auditGap, setAuditGap] = useState<string | null>(null);
  // The answer to an approval made on this page carries the descriptor. It stands in until the
  // proposal, read again, carries its own.
  const [decided, setDecided] = useState<{ id: string; answer: ProposalDecision } | null>(null);

  const refresh = () => {
    setFailure(null);
    reload();
  };

  const act = async (action: 'approve' | 'reject' | 'withdraw') => {
    const problem = reasonError(reason);
    if (problem) {
      setReasonProblem(problem);
      return;
    }
    setReasonProblem('');
    setBusy(true);
    setFailure(null);
    setMessage(null);
    setAuditGap(null);
    try {
      const answer = await proposalsApi[action](id, reason.trim());
      setDecided({ id, answer });
      setMessage(decisionMessage(action, answer?.status));
      if (answer?.audit_complete === false) setAuditGap(answer.request_id ?? '');
      setReason('');
      reload();
    } catch (err) {
      setFailure(classifyProposalFailure(err, FAILED[action]));
      // A refusal can mean that the proposal changed under this page: it is read again.
      reload();
    } finally {
      setBusy(false);
    }
  };

  if (loading && !proposal) {
    return (
      <Page>
        <Loading label="Loading the proposal…" />
      </Page>
    );
  }
  if (isNotFound(cause)) {
    return (
      <Page>
        <p className="text-sm text-slate-600">
          This proposal was not found. <Link to="/proposals" className="text-blue-700 hover:underline">Back to proposals</Link>.
        </p>
      </Page>
    );
  }
  if (error || !proposal) {
    return (
      <Page>
        <ErrorCard title="Couldn’t load the proposal" message={error ?? 'No data was returned.'} onRetry={reload} />
      </Page>
    );
  }

  const answered = decided && decided.id === id ? decided.answer : null;
  // What a decision made on this page answered stands until the proposal, read again, agrees:
  // a read that still says "waiting" right after the decision would offer the decision again.
  const shownStatus = settledStatus(proposal.status, answered?.status);
  const status = statusView(shownStatus);
  const state = proposalState(shownStatus);
  const kind = proposalKind(proposal.kind);
  const offered = offeredProposalActions({ ...proposal, status: shownStatus }, user);
  const direction = kind === 'policy_mode' ? directionOf(proposal.change) : null;
  const tools = toolChanges(proposal.change);
  // The proposal's own descriptor wins; the answer of an approval made here stands in for it.
  const descriptor = proposal.descriptor ?? (proposalState(answered?.status) === 'approved' ? answered?.descriptor : null);

  return (
    <Page>
      <Link to="/proposals" className="text-xs text-slate-600 hover:text-slate-800">← Proposals</Link>
      <div className="mt-2 mb-4 min-w-0">
        <h1 className="text-xl font-semibold text-slate-900 break-words">{changeSummary(proposal)}</h1>
        <div className="flex flex-wrap items-center gap-2 mt-1 text-xs text-slate-600">
          <Badge cls={status.cls} label={status.label} />
          <span>Workstream {workstreamLabel(proposal)}</span>
          <span>
            Proposed{proposal.proposed_by_label ? ` by ${proposal.proposed_by_label}` : ''} · {formatDate(proposal.proposed_at)}
          </span>
        </div>
      </div>

      <div className="space-y-5">
        <p className="text-sm text-slate-700 bg-slate-100 rounded-lg px-3 py-2">{effectNote(proposal.kind)}</p>

        {message && (
          <p className="text-sm text-slate-900 bg-emerald-50 border border-emerald-200 rounded-lg px-3 py-2" role="status">
            {message}
          </p>
        )}
        {auditGap !== null && (
          <p className="text-sm text-amber-900 bg-amber-50 border border-amber-200 rounded-lg px-3 py-2" role="alert">
            {AUDIT_INCOMPLETE_NOTE}
            {auditGap && (
              <>
                {' '}Reference: <span className="font-mono break-all">{auditGap}</span>
              </>
            )}
          </p>
        )}
        <ActionFailurePanel failure={failure} onRefresh={refresh} />

        {(state === 'approved' || state === 'rejected') && (proposal.decision_reason || proposal.decided_by_label || proposal.decided_at) && (
          <div className={`${CARD} p-5`}>
            <h2 className="text-sm font-semibold text-slate-900">Decision</h2>
            <p className="text-sm text-slate-700 mt-1 break-words">{proposal.decision_reason || 'No reason was recorded.'}</p>
            <p className="text-xs text-slate-600 mt-1">
              {proposal.decided_by_label || 'Decided'}
              {proposal.decided_by_role ? ` (${proposal.decided_by_role})` : ''} · {formatDate(proposal.decided_at)}
            </p>
          </div>
        )}

        {offered.note && (
          <p className="text-sm text-amber-900 bg-amber-50 border border-amber-200 rounded-lg px-3 py-2" role="status">
            {offered.note}
          </p>
        )}

        {/* Who decides is said to every reader of a proposal that waits, its proposer included. A decider reads it with the decision. */}
        {state === 'proposed' && !offered.decide && <p className="text-sm text-slate-600">{WHO_DECIDES}</p>}

        {offered.decide && (
          <section aria-labelledby="proposal-decision" className={`${CARD} p-5`}>
            <h2 id="proposal-decision" className="text-sm font-semibold text-slate-900">Decide</h2>
            <p className="text-sm text-slate-600 mt-1">{WHO_DECIDES}</p>
            <label htmlFor="proposal-decision-reason" className="block text-sm font-medium text-slate-800 mt-3">
              Reason <span className="text-slate-600 font-normal">(required)</span>
            </label>
            <textarea
              id="proposal-decision-reason"
              rows={3}
              className="mt-1 w-full px-3 py-2 text-sm rounded-lg border border-slate-400 bg-white"
              value={reason}
              maxLength={REASON_MAX}
              aria-required
              aria-invalid={reasonProblem ? true : undefined}
              aria-describedby={reasonProblem ? 'proposal-decision-reason-error' : undefined}
              onChange={(e) => {
                setReason(e.target.value);
                if (reasonProblem) setReasonProblem('');
              }}
            />
            {reasonProblem && <p id="proposal-decision-reason-error" className="text-xs text-red-700 mt-1">{reasonProblem}</p>}
            <div className="flex gap-2 mt-3">
              <button type="button" className={APPROVE} disabled={busy} onClick={() => void act('approve')}>Approve</button>
              <button type="button" className={DANGER} disabled={busy} onClick={() => void act('reject')}>Reject</button>
            </div>
          </section>
        )}

        {/* The proposer's own way out while the proposal waits. Never offered together with a decision. */}
        {offered.withdraw && (
          <section aria-labelledby="proposal-withdraw" className={`${CARD} p-5`}>
            <h2 id="proposal-withdraw" className="text-sm font-semibold text-slate-900">Withdraw this proposal</h2>
            <p className="text-sm text-slate-600 mt-1">{WITHDRAW_NOTE}</p>
            <label htmlFor="proposal-withdraw-reason" className="block text-sm font-medium text-slate-800 mt-3">
              Reason <span className="text-slate-600 font-normal">(required)</span>
            </label>
            <textarea
              id="proposal-withdraw-reason"
              rows={2}
              className="mt-1 w-full px-3 py-2 text-sm rounded-lg border border-slate-400 bg-white"
              value={reason}
              maxLength={REASON_MAX}
              aria-required
              aria-invalid={reasonProblem ? true : undefined}
              aria-describedby={reasonProblem ? 'proposal-withdraw-reason-error' : undefined}
              onChange={(e) => {
                setReason(e.target.value);
                if (reasonProblem) setReasonProblem('');
              }}
            />
            {reasonProblem && <p id="proposal-withdraw-reason-error" className="text-xs text-red-700 mt-1">{reasonProblem}</p>}
            <button type="button" className={`${SECONDARY} mt-3`} disabled={busy} onClick={() => void act('withdraw')}>
              Withdraw proposal
            </button>
          </section>
        )}

        <section aria-labelledby="proposal-change" className={`${CARD} p-5`}>
          <h2 id="proposal-change" className="text-sm font-semibold text-slate-900 mb-3">Proposed change</h2>
          <dl className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-x-8 gap-y-4">
            <Field label="Workstream"><span className="break-words">{workstreamLabel(proposal)}</span></Field>
            <Field label="Kind">{kindLabel(proposal.kind)}</Field>
            <Field label="Proposal id"><span className="font-mono text-xs break-all">{proposal.proposal_id}</span></Field>
            {kind === 'policy_mode' && (
              <Field className="sm:col-span-2 lg:col-span-3" label="Change of mode">
                {changeSummary(proposal)}
                {direction && <span className="block text-slate-600">{DIRECTIONS[direction].effect}</span>}
              </Field>
            )}
            {kind === 'tool_subscription' && (
              <>
                <Field label="Tools to add">
                  {tools.add.length === 0 ? 'None' : <span className="font-mono text-xs break-all">{tools.add.join(', ')}</span>}
                </Field>
                <Field label="Tools to remove">
                  {tools.remove.length === 0 ? 'None' : <span className="font-mono text-xs break-all">{tools.remove.join(', ')}</span>}
                </Field>
              </>
            )}
            <Field className="sm:col-span-2 lg:col-span-3" label="Reason">
              <span className="whitespace-pre-wrap break-words">{proposal.reason || 'Not recorded'}</span>
            </Field>
            <Field label="Proposed by">
              <span className="break-words">{proposal.proposed_by_label || 'Not recorded'}</span>
              {proposal.proposed_by_role && <span className="block text-xs text-slate-600">{proposal.proposed_by_role}</span>}
            </Field>
            <Field label="Proposed">{formatDate(proposal.proposed_at)}</Field>
          </dl>
        </section>

        <StoredCheck proposal={proposal} />

        {state === 'approved' && <Descriptor proposal={proposal} descriptor={descriptor} />}

        <History proposal={proposal} />
      </div>
    </Page>
  );
}
