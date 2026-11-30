// SPDX-License-Identifier: Apache-2.0
// Derived from Agentic Governance Platform (Apache-2.0); modified for the Agent Factory Portal.
import { useMemo, useState } from 'react';
import {
  ResponsiveContainer, ComposedChart, Area, Line, XAxis, YAxis, CartesianGrid, Tooltip, Legend,
  PieChart, Pie, Cell,
} from 'recharts';
import { observabilityApi } from '../../../api/client';
import BilledCostCard from '../../cost/BilledCostCard';
import { USAGE_LABEL } from '../../cost/costView';
import { maskAccountIds } from '../../shared/arnDisplay';
import { tooltipStyle } from '../../shared/chartTheme';
import { noReaderSentence } from '../inventory';
import { defaultDateRange } from '../observability/observabilityMetrics';
import { COST_UNAVAILABLE_NOTE, agentMetricsToSeries, costText, emptyState, fmtUsd } from './agentObservability';
import { useAsync } from '../../shared/useAsync';
import { DataNotes, NoReaderCard, ObsEmptyCard } from './ObsEmptyCard';

const CARD = 'bg-white/70 backdrop-blur rounded-xl border border-slate-200/60 shadow-sm p-5';

const fmtInt = (n: number) => n.toLocaleString();

const NO_USAGE = {
  title: 'No usage in this window',
  body: 'No usage was recorded for this agent in the selected dates. Token usage and invocations appear here once the agent has been invoked. Try widening the date range.',
};

/**
 * The Cost tab of an agent: what was billed, then what was used.
 *
 * The two come from different places and are labelled so. Billed cost is what AWS Cost
 * Explorer reports for the agent's tag, read from the API's snapshot. Usage is the agent's
 * telemetry over a date range: invocations and tokens, which telemetry counts and may not be
 * able to price.
 *
 * Usage is read with the reader role of the agent's account. Without one (`noReader`) that
 * part says so instead of asking the API. Billed cost is asked for either way: the API says
 * what there is, or why there is none.
 */
export default function CostTab({ agentId, noReader = false }: { agentId: string; noReader?: boolean }) {
  return (
    <div className="space-y-6">
      <BilledCostCard agentId={agentId} />
      <section aria-labelledby="usage-heading" className="space-y-4">
        <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
          <h2 id="usage-heading" className="text-sm font-semibold text-slate-900">Usage</h2>
          <span className="text-xs text-slate-600">{USAGE_LABEL}</span>
        </div>
        {noReader ? <NoReaderCard body={noReaderSentence('its usage')} /> : <Usage agentId={agentId} />}
      </section>
    </div>
  );
}

/** Cost, tokens and trace counts for one agent over a date range, from its telemetry. */
function Usage({ agentId }: { agentId: string }) {
  const [range, setRange] = useState(() => defaultDateRange());
  const { data: metrics, loading, error } = useAsync(
    () => observabilityApi.getAgentMetrics(agentId, { dateFrom: range.dateFrom, dateTo: range.dateTo }),
    [agentId, range.dateFrom, range.dateTo],
    'Failed to load cost metrics',
  );

  const costAvailable = metrics?.cost_available !== false;
  const notes = [...(costAvailable ? [] : [COST_UNAVAILABLE_NOTE]), ...(metrics?.warnings ?? [])];
  const series = useMemo(() => agentMetricsToSeries(metrics, range), [metrics, range]);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="flex items-end gap-4">
          <div>
            <label htmlFor="cost-from" className="block text-[11px] font-medium text-slate-600 uppercase tracking-wide mb-1">From</label>
            <input
              id="cost-from"
              type="date"
              value={range.dateFrom}
              max={range.dateTo}
              onChange={(e) => setRange((r) => ({ ...r, dateFrom: e.target.value }))}
              className="px-3 py-1.5 border border-slate-200 rounded-lg text-sm text-slate-700 bg-white"
            />
          </div>
          <div>
            <label htmlFor="cost-to" className="block text-[11px] font-medium text-slate-600 uppercase tracking-wide mb-1">To</label>
            <input
              id="cost-to"
              type="date"
              value={range.dateTo}
              min={range.dateFrom}
              onChange={(e) => setRange((r) => ({ ...r, dateTo: e.target.value }))}
              className="px-3 py-1.5 border border-slate-200 rounded-lg text-sm text-slate-700 bg-white"
            />
          </div>
        </div>
        {loading && (
          <div className="flex items-center gap-2 text-xs text-slate-600">
            <span className="w-3.5 h-3.5 border-2 border-slate-300 border-t-slate-500 rounded-full animate-spin" />
            Loading cost metrics…
          </div>
        )}
      </div>

      {error ? (
        <ObsEmptyCard title="Couldn't load cost metrics" body={error} tone="amber" />
      ) : series.isEmpty && !loading ? (
        <>
          <DataNotes notes={metrics?.warnings ?? []} />
          <ObsEmptyCard {...emptyState(metrics?.warnings, 'usage', NO_USAGE)} />
        </>
      ) : (
        <>
          <DataNotes notes={notes} />
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
            <Kpi label="Total Cost" value={costText(series.totals.cost, costAvailable)} sub="model spend (USD)" color="#b45309" />
            <Kpi label="Total Tokens" value={fmtInt(series.totals.tokens)} sub="input + output" color="#4338ca" />
            <Kpi label="Total Traces" value={fmtInt(series.totals.traces)} sub="invocations" color="#1d4ed8" />
          </div>

          <div className="grid grid-cols-1 lg:grid-cols-[2fr_1fr] gap-4">
            <div className={CARD}>
              <div className="text-sm font-semibold text-slate-900 mb-3">Cost &amp; Traces</div>
              {series.timeseries.length > 0 ? (
                <ResponsiveContainer width="100%" height={220}>
                  <ComposedChart data={series.timeseries}>
                    <defs>
                      <linearGradient id="agentCostGrad" x1="0" y1="0" x2="0" y2="1">
                        <stop offset="0%" stopColor="#f59e0b" stopOpacity={0.3} />
                        <stop offset="100%" stopColor="#f59e0b" stopOpacity={0} />
                      </linearGradient>
                    </defs>
                    <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                    <XAxis dataKey="date" tick={{ fill: '#94a3b8', fontSize: 10 }} />
                    <YAxis yAxisId="cost" tick={{ fill: '#94a3b8', fontSize: 10 }} unit="$" />
                    <YAxis yAxisId="traces" orientation="right" tick={{ fill: '#94a3b8', fontSize: 10 }} />
                    <Tooltip
                      contentStyle={tooltipStyle}
                      formatter={(v, name) => (name === 'Cost' ? fmtUsd(Number(v)) : fmtInt(Number(v)))}
                    />
                    <Area yAxisId="cost" type="monotone" dataKey="cost" name="Cost" stroke="#f59e0b" fill="url(#agentCostGrad)" strokeWidth={2} />
                    <Line yAxisId="traces" type="monotone" dataKey="traces" name="Traces" stroke="#3b82f6" strokeWidth={2} dot={false} />
                    <Legend wrapperStyle={{ fontSize: '11px', paddingTop: '6px' }} />
                  </ComposedChart>
                </ResponsiveContainer>
              ) : (
                <div className="h-[220px] flex items-center justify-center text-sm text-slate-600">No daily breakdown for this range.</div>
              )}
            </div>

            <div className={CARD}>
              <div className="text-sm font-semibold text-slate-900 mb-3">{costAvailable ? 'Cost by Model' : 'Tokens by Model'}</div>
              {series.byModel.length > 0 ? (
                <>
                  <ResponsiveContainer width="100%" height={180}>
                    <PieChart>
                      <Pie data={series.byModel} dataKey={costAvailable ? 'cost' : 'tokens'} nameKey="model" cx="50%" cy="50%" outerRadius={70} innerRadius={42} paddingAngle={2}>
                        {series.byModel.map((m) => <Cell key={m.model} fill={m.color} />)}
                      </Pie>
                      <Tooltip contentStyle={tooltipStyle} formatter={(v) => (costAvailable ? fmtUsd(Number(v)) : fmtInt(Number(v)))} />
                    </PieChart>
                  </ResponsiveContainer>
                  <div className="grid grid-cols-1 gap-y-1 text-[11px] mt-2">
                    {series.byModel.map((m) => (
                      <div key={m.model} className="flex items-center gap-1.5">
                        <span className="w-2 h-2 rounded-full flex-shrink-0" style={{ background: m.color }} />
                        <span className="text-slate-700 truncate">{m.model}</span>
                        <span className="text-slate-600 ml-auto tabular-nums">{costAvailable ? fmtUsd(m.cost) : fmtInt(m.tokens)}</span>
                      </div>
                    ))}
                  </div>
                </>
              ) : (
                <div className="h-[180px] flex items-center justify-center text-sm text-slate-600">No model breakdown yet.</div>
              )}
            </div>
          </div>

          <div className={CARD}>
            <div className="text-sm font-semibold text-slate-900 mb-3">Cost by User</div>
            {(metrics?.by_user?.length ?? 0) > 0 ? (
              <table className="w-full text-sm">
                <thead>
                  <tr className="text-[11px] uppercase tracking-wide text-slate-600 border-b border-slate-200/70">
                    <th scope="col" className="text-left py-2 font-medium">User</th>
                    <th scope="col" className="text-right py-2 font-medium">Invocations</th>
                    <th scope="col" className="text-right py-2 font-medium">Cost</th>
                  </tr>
                </thead>
                <tbody>
                  {metrics!.by_user.map((u) => (
                    <tr key={u.user_id || '__nouser__'} className="border-b border-slate-100 last:border-0">
                      <td className="py-2.5 text-slate-700">
                        {u.user_id ? maskAccountIds(u.user_id) : <span className="text-slate-600">No caller identity recorded</span>}
                      </td>
                      <td className="py-2.5 text-right text-slate-600 tabular-nums">{fmtInt(u.traces)}</td>
                      <td className="py-2.5 text-right font-semibold text-slate-900 tabular-nums">{costText(u.cost_usd, costAvailable)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : (
              <div className="py-8 text-center text-sm text-slate-600">
                No per-user spend yet. Invocations carrying a caller identity will appear here.
              </div>
            )}
          </div>
        </>
      )}
    </div>
  );
}

function Kpi({ label, value, sub, color }: { label: string; value: string; sub: string; color: string }) {
  return (
    <div className={CARD}>
      <div className="text-[11px] font-medium text-slate-600 uppercase tracking-wide">{label}</div>
      <div className="text-2xl font-semibold mt-1 tabular-nums" style={{ color }}>{value}</div>
      <div className="text-[11px] text-slate-600 mt-0.5">{sub}</div>
    </div>
  );
}
