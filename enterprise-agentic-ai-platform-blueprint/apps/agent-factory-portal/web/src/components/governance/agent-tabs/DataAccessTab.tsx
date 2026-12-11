// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { agentsApi, isRouteNotServed } from '../../../api/client';
import { maskAccountIds } from '../../shared/arnDisplay';
import MaskedCode from '../../shared/MaskedCode';
import { CARD, EmptyCard, ErrorCard, Field, Loading, TABLE_HEAD, TD, TH, formatDate } from '../../shared/ui';
import { useAsync } from '../../shared/useAsync';
import {
  DATA_ACCESS_DETAIL_NOTE,
  DATA_ACCESS_NOT_READABLE_HEADING,
  DATA_ACCESS_RISK_NOTE,
  DATA_ACCESS_SCOPE_NOTE,
  DATA_ACCESS_STALE_NOTE,
  NOT_KNOWN,
  basisText,
  declaredView,
  findingRows,
  guardrailLines,
  kindCounts,
  kindCountsText,
  limitsList,
  memoryRows,
  noFindingText,
  notReadableText,
  policiesReadText,
  showsDetail,
  storeRows,
  unboundedText,
  withheldText,
} from './dataAccessView';

const H3 = 'text-sm font-semibold text-slate-900';

/**
 * What an agent's registration declares about data, beside what the role its Runtime runs as is
 * allowed to reach, with the differences as findings. Read-only. What the comparison does not
 * cover is listed on every answer, with or without findings.
 */
export default function DataAccessTab({ agentId }: { agentId: string }) {
  const { data, loading, error, cause, reload } = useAsync(() => agentsApi.dataAccess(agentId), [agentId], 'Failed to load the data access.');
  if (loading) return <Loading label="Reading what this agent’s role can reach…" />;
  // Only a 404 for the route itself is an API that does not serve the view. One that names the
  // agent (it is no longer among what the caller is shown) is a failure, with the API's sentence.
  if (isRouteNotServed(cause)) {
    return <EmptyCard title="Data access is not available here" body="The API of this deployment does not serve this view." />;
  }
  if (error || !data) {
    return <ErrorCard title="Couldn’t load the data access" message={error ?? 'No data was returned.'} onRetry={reload} />;
  }

  const detailsShown = showsDetail(data);
  const unreadable = notReadableText(data);
  // Nothing of the observed side is shown for an answer that says it could not be read.
  const observed = unreadable ? null : data.observed ?? null;
  const declared = declaredView(data.declared);
  const findings = findingRows(data.findings);
  const stores = storeRows(observed, detailsShown);
  const memories = memoryRows(observed);
  const unbounded = unboundedText(observed?.unbounded);
  const guardrail = guardrailLines(observed?.guardrail);
  const role = (observed?.role_arn ?? '').trim();

  return (
    <section aria-labelledby="data-access-heading" className="space-y-4">
      <div className={`${CARD} p-4`}>
        <h2 id="data-access-heading" className={H3}>Data access</h2>
        <p className="text-sm text-slate-600 mt-1">{DATA_ACCESS_SCOPE_NOTE}</p>
        {!detailsShown && <p className="text-sm text-slate-600 mt-2">{DATA_ACCESS_DETAIL_NOTE}</p>}
        {/* The time is when the role was read, not when the tab was opened: the page says how far it can lag behind. */}
        {(data.assessed_at || !unreadable) && (
          <p className="text-xs text-slate-600 mt-2">
            {data.assessed_at && <>Assessed {formatDate(data.assessed_at)}. </>}
            {!unreadable && DATA_ACCESS_STALE_NOTE}
          </p>
        )}
      </div>

      {unreadable && (
        <div className="rounded-xl border border-slate-300 bg-slate-50 p-4">
          <h3 className={H3}>{DATA_ACCESS_NOT_READABLE_HEADING}</h3>
          <p className="text-sm text-slate-800 mt-1">{unreadable}</p>
        </div>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <div className={`${CARD} p-4`}>
          <h3 className={H3}>Declared</h3>
          <p className="text-xs text-slate-600 mt-0.5">By the agent’s registration.</p>
          {declared.note && <p className="text-sm text-slate-700 mt-3">{declared.note}</p>}
          {declared.rows.length > 0 && (
            <dl className="mt-3 space-y-3">
              {declared.rows.map((row) => (
                <Field key={row.label} label={row.label}>
                  <span className={row.missing ? 'text-slate-600' : 'break-words'}>{row.value}</span>
                </Field>
              ))}
            </dl>
          )}
        </div>

        <div className={`${CARD} p-4`}>
          <h3 className={H3}>Observed</h3>
          {observed ? (
            <>
              <p className="text-xs text-slate-600 mt-0.5">{basisText(observed)}</p>
              <dl className="mt-3 space-y-3">
                <Field label="Role">
                  {role ? <MaskedCode value={role} copyLabel="role ARN" /> : <span className="text-slate-600">{withheldText(detailsShown)}</span>}
                </Field>
                <Field label="Policies">{policiesReadText(observed)}</Field>
                <Field label="Stores the policies name">{kindCountsText(kindCounts(observed, detailsShown))}</Field>
                <Field label="Guardrail">
                  {guardrail.length > 0 ? (
                    guardrail.map((line, index) => <span key={index} className="block">{line}</span>)
                  ) : (
                    <span className="text-slate-600">{NOT_KNOWN}</span>
                  )}
                </Field>
              </dl>
              {unbounded && (
                <p className="text-sm text-amber-900 bg-amber-50 border border-amber-200 rounded-lg px-3 py-2 mt-3">{unbounded}</p>
              )}
            </>
          ) : (
            <p className="text-sm text-slate-600 mt-3">{unreadable ? 'Not read.' : 'The API sent nothing about what was observed.'}</p>
          )}
        </div>
      </div>

      <div className={`${CARD} p-4`}>
        <h3 className={H3}>Findings</h3>
        {findings.length === 0 ? (
          <p className="text-sm text-slate-600 mt-1">{noFindingText(data)}</p>
        ) : (
          <ul className="mt-2 space-y-1.5">
            {findings.map((finding) => (
              <li key={finding.key} className="flex flex-wrap items-baseline gap-2 text-sm">
                <span className="text-xs font-semibold text-slate-700 w-16 shrink-0">{finding.severity}</span>
                <span className="text-slate-800 min-w-0 flex-1 break-words">{finding.text}</span>
                {finding.code && <code className="text-[11px] font-mono text-slate-600 break-all">{finding.code}</code>}
              </li>
            ))}
          </ul>
        )}
        <p className="text-xs text-slate-600 mt-3">{DATA_ACCESS_RISK_NOTE}</p>
      </div>

      {stores.length > 0 && (
        <div className={`${CARD} overflow-hidden`}>
          <h3 className={`${H3} p-4`}>Stores the role’s policies name</h3>
          {/* Nothing but the copy buttons takes focus here, so the region does: it can scroll sideways on a narrow screen. */}
          <div className="overflow-x-auto border-t border-slate-100" tabIndex={0} role="region" aria-label="Stores the role’s policies name">
            <table className="w-full text-sm">
              <caption className="sr-only">Stores the role’s policies name</caption>
              <thead className={TABLE_HEAD}>
                <tr>
                  <th scope="col" className={TH}>Kind</th>
                  <th scope="col" className={TH}>Store</th>
                  <th scope="col" className={TH}>Access</th>
                  <th scope="col" className={TH}>Classification tag</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {stores.map((store) => (
                  <tr key={store.key} className="align-top">
                    <td className={`${TD} text-slate-800 whitespace-nowrap`}>{store.kind}</td>
                    <td className={`${TD} min-w-[16rem]`}>
                      {store.resource ? (
                        <MaskedCode value={store.resource} copyLabel={`ARN ${maskAccountIds(store.resource)}`} />
                      ) : (
                        <span className="text-slate-600">{NOT_KNOWN}</span>
                      )}
                      {store.notes.map((note) => (
                        <span key={note} className="block text-xs text-slate-600 mt-0.5">{note}</span>
                      ))}
                    </td>
                    <td className={`${TD} text-slate-600`}>{store.access}</td>
                    <td className={`${TD} text-slate-600`}>{store.classification}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {memories.length > 0 && (
        <div className={`${CARD} p-4`}>
          <h3 className={H3}>AgentCore Memory</h3>
          <p className="text-xs text-slate-600 mt-0.5">Settings only. No memory event is read.</p>
          <ul className="mt-2 space-y-2">
            {memories.map((memory) => (
              <li key={memory.key} className="text-sm">
                {memory.name ? (
                  <code className="text-xs font-mono text-slate-700 break-all">{memory.name}</code>
                ) : (
                  <span className="text-slate-600">{withheldText(detailsShown)}</span>
                )}
                <span className="block text-slate-600">{memory.facts.join(' ')}</span>
              </li>
            ))}
          </ul>
        </div>
      )}

      {/* Always shown, with or without findings: the observed side is an upper bound from Allow statements. */}
      <div className={`${CARD} p-4`}>
        <h3 className={H3}>Not covered by this comparison</h3>
        <ul className="mt-1 list-disc list-inside text-sm text-slate-600 space-y-0.5">
          {limitsList(data.limits).map((limit) => (
            <li key={limit}>{limit}</li>
          ))}
        </ul>
      </div>
    </section>
  );
}
