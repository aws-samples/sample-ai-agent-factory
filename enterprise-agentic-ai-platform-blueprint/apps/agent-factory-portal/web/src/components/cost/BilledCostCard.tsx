// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { costApi, isRouteNotServed } from '../../api/client';
import { CARD, ErrorCard, Field, Loading, TABLE_HEAD, TD, TH, formatDate } from '../shared/ui';
import { useAsync } from '../shared/useAsync';
import { BILLED_LABEL, NOT_AVAILABLE, agentCostView, type AgentCostView } from './costView';

const when = (iso: string) => formatDate(iso);

/** An amount in the size of a figure, or the words that stand in for one in the size of words. */
function Figure({ value }: { value: string }) {
  return value === NOT_AVAILABLE ? (
    <span className="text-base font-semibold text-slate-700">{value}</span>
  ) : (
    <span className="text-2xl font-semibold text-slate-900 tabular-nums">{value}</span>
  );
}

/** The card below its heading, for one answer of the API. Exported so that a test can draw every state of it. */
export function BilledCostBody({ view }: { view: AgentCostView }) {
  return (
    <>
      {view.figures ? (
        <>
          <dl className="grid grid-cols-1 sm:grid-cols-2 gap-4 mt-3">
            <Field label={view.monthLabel}><Figure value={view.monthToDate} /></Field>
            <Field label={view.previousLabel}><Figure value={view.previousMonth} /></Field>
          </dl>
          {/* What the API says of the figure, for example that other Runtimes carry the same tags. */}
          {view.detail && <p className="text-sm text-slate-700 mt-3 max-w-3xl">{view.detail}</p>}
        </>
      ) : (
        // No amount is drawn for a state that has none: the state is said, and why.
        <div className="mt-3">
          <p className="text-sm font-semibold text-slate-900">{view.heading}</p>
          <p className="text-sm text-slate-700 mt-1 max-w-3xl">{view.detail}</p>
        </div>
      )}
      {view.stale && (
        <p className="text-xs text-amber-900 bg-amber-50 border border-amber-200 rounded-lg px-3 py-2 mt-3" role="status">{view.stale}</p>
      )}
      <div className="mt-3 space-y-1 text-xs text-slate-600 max-w-3xl">
        {view.basis && <p>{view.basis}</p>}
        {view.tagLine && <p>{view.tagLine}</p>}
        {(view.collected || view.lag) && (
          <p>
            {view.collected && <>{view.collected} </>}
            {view.lag}
          </p>
        )}
        {view.budget.map((line) => (
          <p key={line}>{line}</p>
        ))}
      </div>
      {view.daily.length > 0 && (
        <details className="mt-3">
          <summary className="text-sm text-blue-700 cursor-pointer w-fit">
            Daily cost of the last {view.daily.length === 1 ? 'day' : `${view.daily.length} days`}
          </summary>
          <div className="overflow-x-auto mt-2 max-w-md" tabIndex={0} role="region" aria-label="Daily billed cost">
            <table className="w-full text-sm">
              <caption className="sr-only">Daily billed cost</caption>
              <thead className={TABLE_HEAD}>
                <tr>
                  <th scope="col" className={TH}>Day</th>
                  <th scope="col" className={`${TH} text-right`}>Billed</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {view.daily.map((day) => (
                  <tr key={day.date}>
                    <td className={`${TD} text-slate-700`}>{day.date}</td>
                    <td className={`${TD} text-right tabular-nums text-slate-800`}>{day.amount}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      )}
    </>
  );
}

/**
 * What AWS billed for one agent, above the telemetry of its Cost tab. Read from the API's
 * snapshot: one request, and nothing to press but Retry.
 *
 * Against an API that does not serve billed cost (it answers 404 for the route) the card is
 * absent and the tab reads as it did before. A 404 that names the agent is a failure, shown
 * with the API's sentence.
 */
export default function BilledCostCard({ agentId }: { agentId: string }) {
  const { data, loading, error, cause, reload } = useAsync(() => costApi.agent(agentId), [agentId], 'Failed to load the billed cost.');
  if (isRouteNotServed(cause)) return null;
  // Any other failure is shown as one, with Retry: it is never taken for "no cost".
  if (!loading && (error || !data)) {
    return <ErrorCard title="Couldn’t load the billed cost" message={error ?? 'No data was returned.'} onRetry={reload} />;
  }
  return (
    <section aria-labelledby="billed-cost-heading" className={`${CARD} p-5`}>
      <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
        <h2 id="billed-cost-heading" className="text-sm font-semibold text-slate-900">Billed cost</h2>
        <span className="text-xs text-slate-600">{BILLED_LABEL}</span>
      </div>
      {loading || !data ? (
        <div className="mt-3"><Loading label="Loading the billed cost…" /></div>
      ) : (
        <BilledCostBody view={agentCostView(data, when)} />
      )}
    </section>
  );
}
