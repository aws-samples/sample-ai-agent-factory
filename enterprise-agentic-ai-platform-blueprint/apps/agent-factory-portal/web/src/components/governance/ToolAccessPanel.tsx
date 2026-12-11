// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { Link } from 'react-router-dom';
import { agentsApi, isRouteNotServed } from '../../api/client';
import type { GatewayToolAccess } from '../../api/client';
import { enforcementLabel } from './cedarPosture';
import { DataNotes } from './agent-tabs/ObsEmptyCard';
import { toolGatewayPath } from '../shared/pagePaths';
import { Badge, CARD, ErrorCard, Loading, TABLE_HEAD, TD, TH, formatDate } from '../shared/ui';
import { useAsync } from '../shared/useAsync';
import {
  RUNTIME_ROLE_UNKNOWN_NOTE,
  TOOL_ACCESS_SCOPE_NOTE,
  catalogueLabel,
  declaredLabel,
  effectiveVerdict,
  linkSourceText,
  modeNote,
  notEvaluatedList,
  policyLabel,
  principalText,
  reasonTexts,
  shownNotes,
  showsWouldBe,
  targetText,
  wouldBeText,
} from './toolAccessView';

function GatewayTools({ gateway }: { gateway: GatewayToolAccess }) {
  const tools = gateway.tools ?? [];
  const wouldBe = showsWouldBe(gateway);
  const notDeployed = gateway.declared_not_deployed ?? [];
  const linkedBy = linkSourceText(gateway.link_source);
  return (
    <div className={`${CARD} overflow-hidden`}>
      <div className="p-4">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="text-sm font-semibold text-slate-900">
            <Link to={toolGatewayPath(gateway.mcp_id)} className="text-blue-700 hover:underline">{gateway.mcp_name || gateway.mcp_id}</Link>
          </h3>
          <Badge cls="bg-slate-100 text-slate-700" label={enforcementLabel(gateway.enforcement_mode)} />
        </div>
        <p className="text-sm text-slate-600 mt-1">
          {modeNote(gateway.enforcement_mode)}
          {linkedBy && <> {linkedBy}</>}
        </p>
        {notDeployed.length > 0 && (
          <p className="text-xs text-amber-900 bg-amber-50 border border-amber-200 rounded-lg px-3 py-2 mt-2">
            Declared by the registration and not served by this gateway: <span className="font-mono break-all">{notDeployed.join(', ')}</span>
          </p>
        )}
        <div className="mt-2"><DataNotes notes={shownNotes(gateway.warnings)} /></div>
      </div>
      {tools.length === 0 ? (
        <p className="px-4 pb-4 text-sm text-slate-600">No tool of this gateway was read, so nothing is said about its tools.</p>
      ) : (
        <div className="overflow-x-auto border-t border-slate-100">
          <table className="w-full text-sm">
            <caption className="sr-only">What the policy engine of {gateway.mcp_name || gateway.mcp_id} decides for this agent, per tool</caption>
            <thead className={TABLE_HEAD}>
              <tr>
                <th scope="col" className={TH}>Tool</th>
                <th scope="col" className={TH}>Tools catalog</th>
                <th scope="col" className={TH}>Registration</th>
                <th scope="col" className={TH}>Policy</th>
                <th scope="col" className={TH}>Policy engine today</th>
                {wouldBe && <th scope="col" className={TH}>If enforced</th>}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {tools.map((tool, index) => {
                const verdict = effectiveVerdict(tool.effective);
                const reasons = reasonTexts(tool);
                const principal = principalText(tool);
                const target = targetText(tool);
                const policyIds = tool.policy_ids ?? [];
                return (
                  <tr key={`${tool.qualified_name ?? tool.tool_name}/${index}`} className="align-top">
                    <td className={`${TD} min-w-[12rem]`}>
                      <span className="font-medium text-slate-800 break-words">{tool.tool_name}</span>
                      {tool.qualified_name && tool.qualified_name !== tool.tool_name && (
                        <span className="block text-xs font-mono text-slate-600 break-all">{tool.qualified_name}</span>
                      )}
                      {target && <span className="block text-xs text-slate-600 break-words">{target}</span>}
                    </td>
                    <td className={`${TD} text-slate-600`}>
                      {catalogueLabel(tool.catalogue)}
                      {tool.tool_id && <span className="block text-xs font-mono break-all">{tool.tool_id}</span>}
                    </td>
                    <td className={`${TD} text-slate-600`}>{declaredLabel(tool.declared)}</td>
                    <td className={`${TD} text-slate-600`}>
                      {policyLabel(tool.policy)}
                      {principal && <span className="block text-xs">{principal}</span>}
                      {policyIds.length > 0 && <span className="block text-xs font-mono break-all">{policyIds.join(', ')}</span>}
                    </td>
                    <td className={TD}>
                      <Badge cls={verdict.cls} label={verdict.label} title={verdict.hint} />
                      {reasons.length > 0 ? (
                        <ul className="mt-1 space-y-0.5 text-xs text-slate-600">
                          {reasons.map((reason) => (
                            <li key={reason}>{reason}</li>
                          ))}
                        </ul>
                      ) : (
                        <span className="sr-only"> {verdict.hint}</span>
                      )}
                    </td>
                    {wouldBe && <td className={`${TD} text-slate-700`}>{wouldBeText(tool.would_be)}</td>}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

/**
 * What the policy engine of each gateway decides for this agent, tool by tool. Read-only. It
 * shows nothing at all against an API that does not serve the analysis (a 404 for the route),
 * so the tab reads as it did before. A 404 that names the agent is a failure like any other,
 * shown with the API's sentence and Retry.
 */
export default function ToolAccessPanel({ agentId }: { agentId: string }) {
  const { data, loading, error, cause, reload } = useAsync(() => agentsApi.toolAccess(agentId), [agentId], 'Failed to load the effective access.');
  if (isRouteNotServed(cause)) return null;

  return (
    <section aria-labelledby="tool-access" className="space-y-4">
      <div className={`${CARD} p-4`}>
        <h2 id="tool-access" className="text-sm font-semibold text-slate-900">Effective access per tool</h2>
        <p className="text-sm text-slate-600 mt-1">{TOOL_ACCESS_SCOPE_NOTE}</p>
        {data && (
          <>
            <h3 className="text-xs font-semibold text-slate-800 mt-3">Not evaluated here</h3>
            <ul className="mt-1 list-disc list-inside text-xs text-slate-600 space-y-0.5">
              {notEvaluatedList(data.not_evaluated).map((layer) => (
                <li key={layer}>{layer}</li>
              ))}
            </ul>
            {data.runtime_role_known === false && (
              <p className="text-xs text-amber-900 bg-amber-50 border border-amber-200 rounded-lg px-3 py-2 mt-3">{RUNTIME_ROLE_UNKNOWN_NOTE}</p>
            )}
            {data.evaluated_at && <p className="text-xs text-slate-600 mt-3">Evaluated {formatDate(data.evaluated_at)}.</p>}
          </>
        )}
      </div>
      {loading ? (
        <Loading label="Working out the effective access…" />
      ) : error || !data ? (
        <ErrorCard title="Couldn’t load the effective access" message={error ?? 'No data was returned.'} onRetry={reload} />
      ) : (data.gateways ?? []).length === 0 ? (
        <div className={`${CARD} p-5 text-sm text-slate-600`}>No tool gateway is linked to this agent, so there is no tool to evaluate.</div>
      ) : (
        data.gateways.map((gateway) => <GatewayTools key={gateway.mcp_id} gateway={gateway} />)
      )}
    </section>
  );
}
