// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { useState } from 'react';
import type { EvalRuns } from '../api/client';
import { Badge, TABLE_HEAD, TD, TH, formatDate } from '../components/shared/ui';
import { useFeatures } from '../config/features';
import { useUser } from '../contexts/UserContext';
import ActionFailurePanel from './ActionFailurePanel';
import { REASON_MAX, REASON_MIN, reasonError, shortSha256 } from './decisionRules';
import type { ActionFailure } from './registrationsClient';
import { AUDIT_INCOMPLETE_NOTE, HISTORY_TRUNCATED_NOTE, outcomeView } from './registrationView';
import { classifyReleaseFailure, releaseApi, rereadsEvidence, type ReleaseDecisionResult } from './releaseClient';
import {
  ATTEST_HINT,
  ATTEST_LABEL,
  ATTEST_MISSING,
  DECISION_EFFECTS,
  HISTORY_SCOPE_NOTE,
  JUST_DECIDED_NOTE,
  NO_ENTRY,
  NO_EVIDENCE_ROWS,
  READING_AGAIN_NOTE,
  RECORD_NOTE,
  TWO_PERSON_NOTE,
  WAITING_SINCE_NOT_KNOWN,
  WHO_DECIDES_RELEASE,
  afterHold,
  afterRead,
  approvalName,
  beforeApproval,
  enteredFor,
  evidenceRows,
  offeredRelease,
  pausedMoreLine,
  pendingApproval,
  releaseActionLabel,
  releaseHistoryRows,
  releaseMessage,
  releaseRequest,
  stateNote,
  waitingSince,
  withAttestation,
  withReason,
  type BeforeApproval,
  type DecisionEntry,
  type SentDecision,
} from './releaseView';

const DANGER = 'px-3.5 py-1.5 rounded-lg bg-red-700 text-white text-sm font-medium hover:bg-red-800 disabled:opacity-50';
const APPROVE = 'px-3.5 py-1.5 rounded-lg bg-emerald-700 text-white text-sm font-medium hover:bg-emerald-800 disabled:opacity-50';
const SECONDARY = 'px-3 py-1.5 rounded-lg bg-white border border-slate-300 text-slate-700 text-xs font-medium hover:bg-slate-50';
const PANEL = 'rounded-xl border p-5 space-y-4';

/**
 * This browser's clock, in milliseconds. It is read where an answer arrives and where a person
 * asks for the evidence again, never while the panel is drawn.
 */
const clock = (): number => Date.now();

interface Decided {
  decision: 'approve' | 'reject';
  executionId: string;
  result: ReleaseDecisionResult;
  /** What the API said was deployed before the approval the decision was sent for. */
  before: BeforeApproval | null;
}

/** The release decisions taken through the portal for the agent's Workstream, refusals included. */
function Decisions({ runs }: { runs: EvalRuns }) {
  const rows = releaseHistoryRows(runs.release_decisions);
  if (rows.length === 0) return null;
  return (
    <div>
      <h3 className="text-sm font-semibold text-slate-900 mb-2">Release decisions taken through the portal</h3>
      {/* Nothing in this table takes focus, so the region does: it can scroll sideways on a narrow screen. */}
      <div className="rounded-lg border border-slate-200 bg-white overflow-x-auto" tabIndex={0} role="region" aria-label="Release decisions">
        <table className="w-full text-sm">
          <thead className={TABLE_HEAD}>
            <tr>
              <th scope="col" className={TH}>When</th>
              <th scope="col" className={TH}>Who</th>
              <th scope="col" className={TH}>Decision</th>
              <th scope="col" className={TH}>Outcome</th>
              <th scope="col" className={TH}>Execution</th>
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
                  <td className={`${TD} text-slate-700`}>
                    {releaseActionLabel(row.action)}
                    {/* Only an answer the pipeline took is one it was told. */}
                    {row.told && <span className="block text-xs text-slate-600">Pipeline told: {row.told}</span>}
                    {row.pipelineNote && <span className="block text-xs text-slate-600">{row.pipelineNote}</span>}
                  </td>
                  <td className={`${TD} whitespace-nowrap`}><Badge cls={`${outcome.cls} whitespace-nowrap`} label={outcome.label} /></td>
                  <td className={`${TD} font-mono text-xs text-slate-700 break-all`}>{row.execution || 'Not recorded'}</td>
                  <td className={`${TD} text-slate-600 break-words`}>{row.reason || 'Not recorded'}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <p className="text-xs text-slate-600 mt-2">
        {HISTORY_SCOPE_NOTE}
        {runs.release_decisions_truncated === true && <> {HISTORY_TRUNCATED_NOTE}</>}
      </p>
    </div>
  );
}

/**
 * The production approval of an agent's Workload pipeline: whether one waits, the evidence
 * beside the decision, the decision itself for a person to whom it is open, and the decisions
 * taken before. Everyone who reads the agent's release evidence is shown what waits and the
 * evidence; Approve and Reject are offered only where the API says the decision is open to the
 * caller and the deployment takes it. Part of the governed actions feature: the Release
 * evidence view loads it only then, and only when the API's answer carries something of a
 * release approval.
 *
 * A pipeline that is paused at a manual approval the portal does not decide is said as a note,
 * with the stage and the step: it is answered in the pipeline, and no button is drawn for it.
 *
 * `onDecided` is called after a decision was sent, and after a refusal that can mean that
 * what waits is no longer what was shown, so that the view reads the evidence again. `reading`
 * is true while it does: no decision is taken on an answer that is about to be replaced.
 */
export default function ReleaseApprovalPanel({ runs, reading = false, onDecided }: { runs: EvalRuns; reading?: boolean; onDecided: () => void }) {
  const features = useFeatures();
  const { user } = useUser();
  // The reason and the statement, each held with what it was entered for: neither is carried
  // to an approval it was not given for when the evidence, read again, shows another one.
  const [entry, setEntry] = useState<DecisionEntry>(NO_ENTRY);
  const [reasonProblem, setReasonProblem] = useState('');
  const [attestProblem, setAttestProblem] = useState(false);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<ActionFailure | null>(null);
  const [decided, setDecided] = useState<Decided | null>(null);
  const [sent, setSent] = useState<SentDecision | null>(null);
  // Each answer of the read is looked at once, when it arrives: a read that no longer lists
  // the approval a decision was sent for settles that decision, so that the same execution is
  // offered again when it waits anew. What was marked on the form belonged to the answer before.
  const [seen, setSeen] = useState(runs);
  if (seen !== runs) {
    setSeen(runs);
    setSent((was) => afterRead(was, runs));
    setReasonProblem('');
    setAttestProblem(false);
  }

  const pending = pendingApproval(runs);
  const note = stateNote(runs);
  const evidence = pending ? (runs.release_evidence ?? null) : null;
  const offered = offeredRelease({ features, user, runs, sent });
  const entered = enteredFor(entry, runs);
  const rows = evidenceRows(evidence);
  const reference = shortSha256(evidence?.evidence_sha256);
  const message = decided ? releaseMessage(decided.decision, decided.result, decided.before) : null;
  const before = beforeApproval(pending);
  // Since when it waits, where the API says a time. Where it does not, that is said in words.
  const since = waitingSince(pending);

  const decide = async (decision: 'approve' | 'reject') => {
    // Nothing is decided on an answer that is being read again.
    if (busy || reading) return;
    const problem = reasonError(entered.reason);
    const unattested = decision === 'approve' && offered.attest && !entered.attested;
    setReasonProblem(problem ?? '');
    setAttestProblem(unattested);
    if (problem || unattested) return;
    const request = releaseRequest(decision, runs, entered.reason, entered.attested);
    if (!request) return;
    setBusy(true);
    setFailure(null);
    try {
      const result = await (decision === 'approve' ? releaseApi.approve(request.agentId, request.body) : releaseApi.reject(request.agentId, request.body));
      // When the answer arrived, by this browser's clock: a second decision is held back for a limited time after it.
      const answeredAt = clock();
      setDecided({
        decision,
        executionId: request.body.execution_id,
        result: result ?? {},
        // Kept from the approval as it was shown: nothing waits any more once the decision is taken.
        before: beforeApproval(pending),
      });
      setSent({ executionId: request.body.execution_id, decidedAt: result?.decided_at ?? null, sentAt: answeredAt, settled: false });
      setEntry(NO_ENTRY);
      onDecided();
    } catch (err) {
      setFailure(classifyReleaseFailure(err, decision === 'approve' ? 'The release could not be approved' : 'The release could not be rejected'));
      // The refusal can mean that what waits is no longer what was shown: it is read again at once.
      if (rereadsEvidence(err)) onDecided();
    } finally {
      setBusy(false);
    }
  };

  const readAgain = () => {
    setFailure(null);
    onDecided();
  };

  /** Reads the evidence again where a decision is held back. Long after the decision, what waits then is offered. */
  const readAfterDecision = () => {
    const askedAt = clock();
    setSent((was) => afterHold(was, askedAt));
    onDecided();
  };

  const outcome = (
    <>
      {message && decided && (
        <div
          className={`text-sm rounded-lg px-3 py-2 border ${message.tone === 'done' ? 'text-slate-900 bg-emerald-50 border-emerald-200' : 'text-amber-900 bg-amber-50 border-amber-200'}`}
          role="status"
        >
          <p>
            Execution <span className="font-mono text-xs break-all">{decided.executionId}</span>: {message.text}
          </p>
          {decided.result.request_id && (
            <p className="mt-1">
              Reference: <span className="font-mono break-all">{decided.result.request_id}</span>
            </p>
          )}
          {decided.result.summary && (
            <p className="mt-1 break-words">The pipeline was given this summary: {decided.result.summary}</p>
          )}
        </div>
      )}
      {decided?.result.audit_complete === false && (
        <p className="text-sm text-amber-900 bg-amber-50 border border-amber-200 rounded-lg px-3 py-2" role="alert">
          {AUDIT_INCOMPLETE_NOTE}
          {decided.result.request_id && (
            <>
              {' '}Reference: <span className="font-mono break-all">{decided.result.request_id}</span>
            </>
          )}
        </p>
      )}
      {/* A 409 says that what waits is no longer what was shown: the evidence is read again. */}
      <ActionFailurePanel failure={failure} onRefresh={readAgain} refreshHint="Read the evidence again to see what waits now." refreshLabel="Read again" />
      {/* After any other failure the pipeline may have moved on too, so reading again is offered as well. */}
      {failure && failure.kind !== 'conflict' && (
        <button type="button" className={SECONDARY} onClick={readAgain}>
          Read the evidence again
        </button>
      )}
    </>
  );

  if (!pending) {
    // Nothing to decide. What the API says of the approval, what a decision made here did, and the decisions before.
    const history = <Decisions runs={runs} />;
    if (!note && !message && !failure && releaseHistoryRows(runs.release_decisions).length === 0) return null;
    return (
      <section aria-labelledby="release-approval" className={`${PANEL} border-slate-200 bg-white/70`}>
        <div>
          <h2 id="release-approval" className="text-sm font-semibold text-slate-900">Release approval</h2>
          {note && (
            <p className="text-sm text-slate-700 mt-1 break-words">
              <span className="font-medium text-slate-900">{note.heading}.</span> {note.body}
            </p>
          )}
          {/* A pause at a step the portal does not decide: where the pipeline waits. It is shown, and nothing here answers it. */}
          {note?.steps && note.steps.length > 0 && (
            <ul className="mt-1 list-disc list-inside text-sm text-slate-700 space-y-0.5">
              {note.steps.map((step, index) => (
                // The place in the list keeps the keys apart should the API name a step twice.
                <li key={`${index}:${step.name}`} className="break-words">
                  {step.name}
                  {step.since ? `, since ${formatDate(step.since)}` : ''}.
                  {step.execution && (
                    <>
                      {' '}Execution <span className="font-mono text-xs break-all">{step.execution}</span>.
                    </>
                  )}
                </li>
              ))}
              {(note.more ?? 0) > 0 && <li>{pausedMoreLine(note.more ?? 0)}</li>}
            </ul>
          )}
          {note?.after && <p className="text-sm text-slate-700 mt-1">{note.after}</p>}
        </div>
        {outcome}
        {history}
      </section>
    );
  }

  return (
    <section aria-labelledby="release-approval" className={`${PANEL} border-amber-300 bg-amber-50/40`}>
      <div>
        <h2 id="release-approval" className="text-sm font-semibold text-slate-900">Waiting for approval</h2>
        <p className="text-sm text-slate-800 mt-1">
          {approvalName(pending)} of {pending.pipeline_name ? <span className="font-mono text-xs break-all">{pending.pipeline_name}</span> : 'this agent’s Workload pipeline'} waits for an
          answer{since ? `, since ${formatDate(since)}` : ''}.{!since && <> {WAITING_SINCE_NOT_KNOWN}</>} Execution{' '}
          <span className="font-mono text-xs break-all">{pending.execution_id}</span>.
        </p>
        <ul className="mt-2 list-disc list-inside text-sm text-slate-700 space-y-0.5">
          {DECISION_EFFECTS.map((effect) => (
            <li key={effect}>{effect}</li>
          ))}
        </ul>
        {/* What this execution deployed before the approval, only where the API says it. */}
        {before && (
          <div className="mt-2 text-sm text-slate-700">
            <p>{before.lead}</p>
            {before.sentences.length > 0 && (
              <ul className="mt-1 list-disc list-inside space-y-0.5">
                {before.sentences.map((sentence, index) => (
                  // The API sends each sentence once. The place in the list keeps the keys apart should one come twice.
                  <li key={`${index}:${sentence}`} className="break-words">{sentence}</li>
                ))}
              </ul>
            )}
          </div>
        )}
      </div>

      <div>
        <h3 className="text-sm font-semibold text-slate-900">Evidence for this decision</h3>
        {rows.length === 0 ? (
          <p className="text-sm text-slate-700 mt-1">{NO_EVIDENCE_ROWS}</p>
        ) : (
          <dl className="mt-2 rounded-lg border border-slate-200 bg-white divide-y divide-slate-100">
            {rows.map((row) => (
              <div key={row.key} className="px-4 py-2 sm:grid sm:grid-cols-4 sm:gap-4">
                <dt className="text-xs font-medium text-slate-700">{row.label}</dt>
                <dd className={`text-sm sm:col-span-3 mt-0.5 sm:mt-0 break-words ${row.attention ? 'text-amber-900' : 'text-slate-800'}`}>
                  {row.lines.map((line, index) => (
                    <span key={`${row.key}-${index}`} className="block">{line}</span>
                  ))}
                </dd>
              </div>
            ))}
          </dl>
        )}
        {reference && (
          <p className="text-xs text-slate-600 mt-2">
            Evidence reference: <span className="font-mono">{reference}</span>. Everyone who reads this agent is shown the same evidence, and a decision names it, so two
            people can tell that they looked at the same one.
          </p>
        )}
      </div>

      {outcome}

      {offered.note && (
        <p className="text-sm text-slate-800 bg-white border border-slate-200 rounded-lg px-3 py-2" role="status">
          {offered.note}
        </p>
      )}
      {/* The note asks for a read of the evidence, so the way to it stands beside the note. */}
      {offered.note === JUST_DECIDED_NOTE && (
        <button type="button" className={SECONDARY} disabled={reading} onClick={readAfterDecision}>
          Read the evidence again
        </button>
      )}

      {offered.decide && (
        <div className="rounded-lg border border-slate-200 bg-white p-4">
          <h3 className="text-sm font-semibold text-slate-900">Decide</h3>
          <label htmlFor="release-reason" className="block text-sm font-medium text-slate-800 mt-3">
            Reason <span className="text-slate-600 font-normal">(required)</span>
          </label>
          <textarea
            id="release-reason"
            rows={3}
            className="mt-1 w-full px-3 py-2 text-sm rounded-lg border border-slate-400 bg-white"
            value={entered.reason}
            maxLength={REASON_MAX}
            aria-required
            aria-invalid={reasonProblem ? true : undefined}
            aria-describedby={`release-reason-hint${reasonProblem ? ' release-reason-error' : ''}`}
            onChange={(e) => {
              setEntry((held) => withReason(held, runs, e.target.value));
              if (reasonProblem) setReasonProblem('');
            }}
          />
          <p id="release-reason-hint" className="text-xs text-slate-600 mt-1">
            {REASON_MIN} to {REASON_MAX} characters. It is recorded with the decision, and the pipeline is given its beginning.
          </p>
          {reasonProblem && <p id="release-reason-error" className="text-xs text-red-700 mt-1">{reasonProblem}</p>}

          {offered.attest && (
            <div className="mt-3">
              <label className="flex items-start gap-2 text-sm text-slate-800">
                <input
                  type="checkbox"
                  className="mt-0.5"
                  checked={entered.attested}
                  aria-invalid={attestProblem ? true : undefined}
                  aria-describedby={`release-attest-hint${attestProblem ? ' release-attest-error' : ''}`}
                  onChange={(e) => {
                    setEntry((held) => withAttestation(held, runs, e.target.checked));
                    if (attestProblem) setAttestProblem(false);
                  }}
                />
                <span>{ATTEST_LABEL}</span>
              </label>
              <p id="release-attest-hint" className="text-xs text-slate-600 mt-1">{ATTEST_HINT}</p>
              {attestProblem && <p id="release-attest-error" className="text-xs text-red-700 mt-1">{ATTEST_MISSING}</p>}
            </div>
          )}

          <div className="flex flex-wrap items-center gap-2 mt-3">
            {offered.approve ? (
              <button type="button" className={APPROVE} disabled={busy || reading} onClick={() => void decide('approve')}>
                Approve release
              </button>
            ) : (
              // Shown, visibly unavailable, with the API's reason beside it.
              <button type="button" className={APPROVE} disabled aria-describedby="release-approve-unavailable">
                Approve release
              </button>
            )}
            {offered.reject && (
              <button
                type="button"
                className={DANGER}
                disabled={busy || reading}
                aria-describedby={offered.rejectNote ? 'release-reject-note' : undefined}
                onClick={() => void decide('reject')}
              >
                Reject release
              </button>
            )}
          </div>
          {reading && <p className="text-sm text-slate-800 mt-2" role="status">{READING_AGAIN_NOTE}</p>}
          {offered.approveNote && <p id="release-approve-unavailable" className="text-sm text-slate-800 mt-2">{offered.approveNote}</p>}
          {/* Only for a pipeline whose approval the API refuses for what the pipeline is: what a rejection is there. */}
          {offered.rejectNote && <p id="release-reject-note" className="text-sm text-slate-800 mt-2">{offered.rejectNote}</p>}
        </div>
      )}

      <p className="text-xs text-slate-700">{WHO_DECIDES_RELEASE}</p>
      <p className="text-xs text-slate-700">{TWO_PERSON_NOTE}</p>
      <p className="text-xs text-slate-700">{RECORD_NOTE}</p>

      <Decisions runs={runs} />
    </section>
  );
}
