// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { useId, useState } from 'react';
import { isRouteNotServed, mcpServersApi } from '../../api/client';
import { DataNotes } from './agent-tabs/ObsEmptyCard';
import { maskAccountIds } from '../shared/arnDisplay';
import { CARD, ErrorCard, Loading, TABLE_HEAD, TD, TH, formatDate } from '../shared/ui';
import { useAsync } from '../shared/useAsync';
import {
  DEFAULT_PROMOTION_DAYS,
  NO_POLICY_LABEL,
  OPERATION_NOTE,
  PROMOTION_SCOPE_NOTE,
  PROMOTION_WINDOWS,
  TOTALS_NOTE,
  operationText,
  shortHash,
  showsCounts,
  showsNoPolicy,
  showsOperation,
  sourcesText,
  toolCounts,
  totalRows,
  verdictView,
  type ToolCount,
} from './promotionView';

/** A count of the per-tool table: a denial above zero stands out, as in the totals. */
const countCls = (cell: ToolCount) => (cell.alarming ? 'text-rose-800 font-medium' : 'text-slate-700');

/**
 * The pre-promotion check of a gateway whose policy engine logs without enforcing: what the
 * engine decided in a window, read from its decision metrics. Read-only. The caller renders it
 * only for a gateway in that mode, and it shows nothing against an API that does not serve the
 * check (a 404 for the route). A 404 that names the gateway is a failure like any other, shown
 * with the API's sentence and Retry.
 *
 * A page that shows the check of several gateways gives each card its own `headingId` and
 * names the gateway in `subject`, so that each heading says which gateway it is about.
 */
export default function PromotionCheckCard({
  gatewayId,
  headingId = 'promotion-check',
  subject,
}: {
  gatewayId: string;
  headingId?: string;
  /** The gateway's name, where the page around the card does not already say which gateway this is. */
  subject?: string;
}) {
  const [days, setDays] = useState(DEFAULT_PROMOTION_DAYS);
  const selectId = useId();
  const { data, loading, error, cause, reload } = useAsync(
    () => mcpServersApi.promotionCheck(gatewayId, days),
    [gatewayId, days],
    'Failed to run the promotion check.',
  );
  if (isRouteNotServed(cause)) return null;

  const view = data ? verdictView(data.verdict) : null;
  const hash = shortHash(data?.check_sha256);
  const tools = data?.tools ?? [];
  const withOperation = showsOperation(tools);
  const withNoPolicy = showsNoPolicy(tools);
  const quiet = data?.tools_not_exercised ?? [];

  return (
    <section aria-labelledby={headingId} className={`${CARD} ${view?.ring ?? ''} p-4`}>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 id={headingId} className="text-sm font-semibold text-slate-900">
            Before enforcing: promotion check{subject ? ` of ${subject}` : ''}
          </h2>
          <p className="text-xs text-slate-600 mt-0.5 max-w-2xl">{PROMOTION_SCOPE_NOTE}</p>
        </div>
        <div>
          <label htmlFor={selectId} className="sr-only">Window of the promotion check</label>
          <select
            id={selectId}
            className="px-2.5 py-1.5 text-sm rounded-lg border border-slate-400 bg-white"
            // The heading names the gateway where a page shows more than one check.
            aria-describedby={subject ? headingId : undefined}
            value={days}
            onChange={(e) => setDays(Number(e.target.value))}
          >
            {PROMOTION_WINDOWS.map((w) => (
              <option key={w.days} value={w.days}>{w.label}</option>
            ))}
          </select>
        </div>
      </div>

      {loading ? (
        <div className="mt-3"><Loading label="Reading the policy decisions…" /></div>
      ) : error || !data || !view ? (
        <div className="mt-3">
          <ErrorCard title="Couldn’t run the promotion check" message={error ?? 'No data was returned.'} onRetry={reload} />
        </div>
      ) : (
        <div className="mt-3 space-y-3">
          <div role="status">
            <div className="flex items-center gap-2">
              <span className={`inline-block h-2.5 w-2.5 rounded-full ${view.dot}`} aria-hidden="true" />
              <h3 className="text-sm font-semibold text-slate-900">{view.heading}</h3>
            </div>
            <p className="text-sm text-slate-600 mt-1">{view.body}</p>
          </div>

          <DataNotes notes={(data.warnings ?? []).map((note) => maskAccountIds(note))} />

          {showsCounts(data.verdict) && (
            <>
              <dl className="grid grid-cols-2 lg:grid-cols-4 gap-3">
                {totalRows(data.totals).map((row) => (
                  <div key={row.label} className="rounded-lg border border-slate-200 p-3">
                    <dt className="text-[11px] uppercase tracking-wide text-slate-600 font-medium">{row.label}</dt>
                    <dd className={`text-lg font-semibold mt-0.5 ${row.alarming ? 'text-rose-800' : 'text-slate-900'}`}>{row.value}</dd>
                  </div>
                ))}
              </dl>
              <p className="text-xs text-slate-600">{TOTALS_NOTE}</p>

              {tools.length > 0 && (
                <>
                  <div className="overflow-x-auto rounded-lg border border-slate-200">
                    <table className="w-full text-sm">
                      <caption className="sr-only">Decisions per tool in the window</caption>
                      <thead className={TABLE_HEAD}>
                        <tr>
                          <th scope="col" className={TH}>Tool</th>
                          {withOperation && <th scope="col" className={TH}>Operation</th>}
                          <th scope="col" className={TH}>Allow decisions</th>
                          <th scope="col" className={TH}>Deny decisions</th>
                          {withNoPolicy && <th scope="col" className={TH}>{NO_POLICY_LABEL}</th>}
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        {tools.map((tool) => {
                          const counts = toolCounts(tool);
                          return (
                            <tr key={`${tool.tool_name}/${tool.operation ?? ''}`}>
                              <td className={TD}>
                                <span className="font-mono text-xs text-slate-800 break-all">{tool.tool_name}</span>
                                {tool.listed === false && <span className="block text-xs text-amber-900">Not a tool this gateway lists</span>}
                              </td>
                              {withOperation && <td className={`${TD} font-mono text-xs text-slate-700`}>{operationText(tool.operation)}</td>}
                              <td className={`${TD} ${countCls(counts.allow)}`}>{counts.allow.text}</td>
                              <td className={`${TD} ${countCls(counts.deny)}`}>{counts.deny.text}</td>
                              {withNoPolicy && <td className={`${TD} ${countCls(counts.noPolicy)}`}>{counts.noPolicy.text}</td>}
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                  {withOperation && <p className="text-xs text-slate-600">{OPERATION_NOTE}</p>}
                </>
              )}

              {quiet.length > 0 && (
                <p className="text-xs text-slate-700">
                  <span className="font-medium">No decision in this window for: </span>
                  <span className="font-mono break-all">{quiet.join(', ')}</span>. The check says nothing about these tools.
                </p>
              )}
            </>
          )}

          <p className="text-xs text-slate-600">
            {data.window?.from && data.window?.to ? `Window: ${formatDate(data.window.from)} to ${formatDate(data.window.to)}. ` : ''}
            {sourcesText(data.sources)}
            {hash && (
              <>
                {' '}Check reference: <span className="font-mono">{hash}</span>.
              </>
            )}
          </p>
        </div>
      )}
    </section>
  );
}
