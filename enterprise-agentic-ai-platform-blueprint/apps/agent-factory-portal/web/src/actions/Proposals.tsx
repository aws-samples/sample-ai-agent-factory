// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { useState } from 'react';
import { Link, Route, Routes } from 'react-router-dom';
import { isRouteNotServed } from '../api/client';
import { PROPOSAL_EFFECT_NOTE, mayPropose } from '../components/governance/proposalAccess';
import { isScoped } from '../components/shared/readScope';
import { Badge, CARD, EmptyCard, ErrorCard, Page, PageHeader, TABLE_HEAD, TD, TH, formatDate } from '../components/shared/ui';
import { useAsync } from '../components/shared/useAsync';
import { useUser } from '../contexts/UserContext';
import ProposalDetail from './ProposalDetail';
import ProposalForm from './ProposalForm';
import { proposalsApi } from './proposalsClient';
import {
  OWN_PROPOSAL_NOTE,
  PROPOSALS_SUBTITLE,
  STATE_OPTIONS,
  WHO_DECIDES,
  changeSummary,
  kindLabel,
  proposalState,
  statusView,
  workstreamLabel,
  type ProposalState,
} from './proposalView';

const PRIMARY = 'px-3.5 py-1.5 rounded-lg bg-blue-700 text-white text-sm font-medium hover:bg-blue-800 shrink-0';

/** Said in place of the list against an API that does not serve proposals. */
export const PROPOSALS_NOT_SERVED = {
  title: 'Change proposals are not available here',
  body: 'The API of this deployment does not serve change proposals.',
};

/** Said when the API answers the list with something that is not a list of proposals. */
export const PROPOSALS_UNREADABLE = 'The API answered the list of proposals in a form this page does not read, so nothing is listed. That is not the same as no proposal.';

/** Every proposal the caller is shown, newest first as the API sends them, with a filter by status. */
function ProposalsList() {
  const { user } = useUser();
  const [state, setState] = useState<'all' | ProposalState>('all');
  const { data, loading, error, cause, reload } = useAsync(() => proposalsApi.list(), [], 'Failed to load the proposals.');
  // An answer that is not a list is not drawn as an empty one: the page says that it cannot read it.
  const unreadable = data !== null && !Array.isArray(data);
  // The filter is applied here, on the status as this page reads it: the API's own word for
  // an approved proposal may be another one than the filter's.
  const all = Array.isArray(data) ? data : [];
  const rows = state === 'all' ? all : all.filter((p) => proposalState(p.status) === state);

  return (
    <Page>
      <PageHeader title="Proposals" subtitle={PROPOSALS_SUBTITLE}>
        {mayPropose(user) && (
          <Link to="/proposals/new" className={PRIMARY}>
            Propose a change
          </Link>
        )}
      </PageHeader>

      <p className="text-sm text-slate-700 bg-slate-100 rounded-lg px-3 py-2 mb-3">{PROPOSAL_EFFECT_NOTE}</p>
      <p className="text-sm text-slate-600 mb-4">{WHO_DECIDES}</p>

      {isRouteNotServed(cause) ? (
        <EmptyCard title={PROPOSALS_NOT_SERVED.title} body={PROPOSALS_NOT_SERVED.body} />
      ) : error ? (
        <ErrorCard title="Couldn’t load the proposals" message={error} onRetry={reload} />
      ) : unreadable ? (
        <ErrorCard title="Couldn’t read the proposals" message={PROPOSALS_UNREADABLE} onRetry={reload} />
      ) : (
        <>
          <div className={`${CARD} p-2.5 mb-3 max-w-xs`}>
            <label htmlFor="proposal-status" className="sr-only">Filter by status</label>
            <select
              id="proposal-status"
              className="w-full px-3 py-1.5 text-sm rounded-lg border border-slate-300 bg-white"
              value={state}
              onChange={(e) => setState(e.target.value as 'all' | ProposalState)}
            >
              <option value="all">All statuses</option>
              {STATE_OPTIONS.map((o) => (
                <option key={o.value} value={o.value}>{o.label}</option>
              ))}
            </select>
          </div>
          <div className={`${CARD} overflow-x-auto`}>
            <table className="w-full text-sm">
              <thead className={TABLE_HEAD}>
                <tr>
                  <th scope="col" className={TH}>Change</th>
                  <th scope="col" className={TH}>Workstream</th>
                  <th scope="col" className={TH}>Kind</th>
                  <th scope="col" className={TH}>Status</th>
                  <th scope="col" className={TH}>Proposed by</th>
                  <th scope="col" className={TH}>Proposed</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {loading && (
                  <tr>
                    <td colSpan={6} className="px-4 py-8 text-center text-slate-600 text-sm" role="status">Loading the proposals…</td>
                  </tr>
                )}
                {!loading && rows.map((p) => {
                  const status = statusView(p.status);
                  return (
                    <tr key={p.proposal_id} className="align-top">
                      <td className={TD}>
                        <Link to={`/proposals/${encodeURIComponent(p.proposal_id)}`} className="font-medium text-blue-700 hover:underline break-words">
                          {changeSummary(p)}
                        </Link>
                      </td>
                      <td className={`${TD} text-slate-600 break-words`}>{workstreamLabel(p)}</td>
                      <td className={`${TD} text-slate-600`}>{kindLabel(p.kind)}</td>
                      <td className={`${TD} whitespace-nowrap`}><Badge cls={`${status.cls} whitespace-nowrap`} label={status.label} /></td>
                      <td className={`${TD} text-slate-600 break-words`}>
                        {p.proposed_by_label || 'Not recorded'}
                        {p.proposed_by_me === true && <Badge cls="ml-2 bg-slate-100 text-slate-700" label="You" title={OWN_PROPOSAL_NOTE} />}
                      </td>
                      <td className={`${TD} text-slate-600 whitespace-nowrap`}>{formatDate(p.proposed_at)}</td>
                    </tr>
                  );
                })}
                {!loading && rows.length === 0 && (
                  <tr>
                    <td colSpan={6} className="px-4 py-8 text-center text-slate-600 text-sm">
                      {state !== 'all' && all.length > 0
                        ? 'No proposals with this status.'
                        : isScoped(user)
                          ? 'No proposal for a Workstream of your tenants yet.'
                          : 'No proposal yet.'}
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </>
      )}
    </Page>
  );
}

/**
 * Entry point of the change proposals. The application loads this module only when
 * `features.governedActions` and `features.changeProposals` are both true; nothing outside
 * this folder imports from it except through that one dynamic import.
 */
export default function Proposals() {
  return (
    <Routes>
      <Route index element={<ProposalsList />} />
      <Route path="new" element={<ProposalForm />} />
      <Route path=":id" element={<ProposalDetail />} />
    </Routes>
  );
}
