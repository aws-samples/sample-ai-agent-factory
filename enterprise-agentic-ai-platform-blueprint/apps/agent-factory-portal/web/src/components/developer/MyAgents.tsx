// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { Link } from 'react-router-dom';
import { isNotFound, userApi } from '../../api/client';
import type { MyAgent } from '../../api/client';
import { lifecycleBadge } from '../governance/agentUi';
import { InventoryStateBadge, RiskBadge } from '../governance/InventoryBadges';
import { agentPath } from '../shared/pagePaths';
import { Badge, CARD, EmptyCard, ErrorCard, Loading, Page, PageHeader, TABLE_HEAD, TD, TH, formatDate } from '../shared/ui';
import { useAsync } from '../shared/useAsync';
import { supportClassChip } from './goldenPathView';
import { MY_AGENTS_NOTE, emptyMyAgentsText, evaluationGateText, matchedByText, pipelineView, shortRevision } from './myAgentsView';

const SUBTITLE = 'The agents your groups own or your tenants hold, each with the latest run of its Workload pipeline.';

function PipelineCell({ agent }: { agent: MyAgent }) {
  const view = pipelineView(agent.pipeline);
  const revision = shortRevision(agent.pipeline?.source_revision);
  return (
    <div className="space-y-1">
      <Badge cls={view.cls} label={view.label} />
      {view.detail ? (
        <p className="text-xs text-slate-600">{view.detail}</p>
      ) : (
        <p className="text-xs text-slate-600">
          {agent.pipeline?.started_at ? `Started ${formatDate(agent.pipeline.started_at)}` : 'Start time not known'}
          {revision && (
            <>
              {' · '}
              <span className="font-mono" title={agent.pipeline?.source_summary ?? undefined}>{revision}</span>
            </>
          )}
          <span className="block">{evaluationGateText(agent.pipeline?.evaluation_gate_status)}</span>
        </p>
      )}
    </div>
  );
}

/** The caller's own agents with pipeline status. A filter over what the caller is shown. */
export default function MyAgents() {
  const { data, loading, error, cause, reload } = useAsync(() => userApi.myAgents(), [], 'Failed to load your agents.');

  return (
    <Page>
      <PageHeader title="My agents" subtitle={SUBTITLE} />
      {loading ? (
        <Loading label="Loading your agents…" />
      ) : isNotFound(cause) ? (
        <EmptyCard
          title="“My agents” is not available here"
          body="The API of this deployment does not serve this list. The Agents page lists every agent you are shown."
        />
      ) : error || !data ? (
        <ErrorCard title="Couldn’t load your agents" message={error ?? 'No data was returned.'} onRetry={reload} />
      ) : (
        <div className="space-y-4">
          <p className="text-sm text-slate-600">
            {(data.note ?? '').trim() || MY_AGENTS_NOTE}
            {(data.agents ?? []).length > 0 && <> {matchedByText(data.matched_by)}</>}
          </p>
          {data.truncated && (
            <p className="text-xs text-amber-900 bg-amber-50 border border-amber-200 rounded-lg px-3 py-2" role="status">
              More agents match than are listed here. The Agents page lists them all.
            </p>
          )}
          {(data.agents ?? []).length === 0 ? (
            <EmptyCard title="No agent is matched to you" body={emptyMyAgentsText(data.matched_by)} />
          ) : (
            <div className={`${CARD} overflow-x-auto`}>
              <table className="w-full text-sm">
                <thead className={TABLE_HEAD}>
                  <tr>
                    <th scope="col" className={TH}>Agent</th>
                    <th scope="col" className={TH}>Tenant</th>
                    <th scope="col" className={TH}>State</th>
                    <th scope="col" className={TH}>Golden path</th>
                    <th scope="col" className={TH}>Latest pipeline run</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {data.agents.map((agent) => {
                    const lifecycle = lifecycleBadge(agent.lifecycle_state);
                    const support = supportClassChip(agent.golden_path_support);
                    return (
                      <tr key={agent.agent_id} className="align-top">
                        <td className={`${TD} min-w-[11rem]`}>
                          <Link to={agentPath(agent.agent_id)} className="font-medium text-blue-700 hover:underline break-words">
                            {agent.name || agent.agent_id}
                          </Link>
                          {agent.environment && <span className="block text-xs text-slate-600">{agent.environment}</span>}
                        </td>
                        <td className={`${TD} text-slate-600`}>{agent.tenant_id || 'Not set'}</td>
                        <td className={TD}>
                          <span className="flex flex-wrap items-center gap-1">
                            {agent.contained === true && <Badge cls="bg-red-700 text-white" label="Contained" />}
                            {agent.inventory_state && <InventoryStateBadge state={agent.inventory_state} />}
                            {/* An agent without a registration has no lifecycle; its inventory state says so. */}
                            {agent.lifecycle_state !== 'discovered' && <Badge cls={lifecycle.cls} label={lifecycle.label} />}
                            {agent.risk_level && <RiskBadge level={agent.risk_level} />}
                          </span>
                        </td>
                        <td className={`${TD} min-w-[11rem]`}>
                          {agent.golden_path ? (
                            <>
                              <span className="block text-xs font-mono text-slate-700 break-words">{agent.golden_path.name || 'No name declared'}</span>
                              <span className="block text-xs text-slate-600 mb-1">
                                Version <span className="font-mono text-slate-700">{agent.golden_path.version || 'not declared'}</span>
                              </span>
                            </>
                          ) : null}
                          {support ? <Badge cls={support.cls} label={support.label} title={support.hint} /> : !agent.golden_path && <span className="text-slate-600">Not known</span>}
                        </td>
                        <td className={TD}><PipelineCell agent={agent} /></td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </Page>
  );
}
