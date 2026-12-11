// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { useState } from 'react';
import { Link } from 'react-router-dom';
import { fleetApi } from '../api/client';
import { searchFromFilters, type InventoryFilters } from './governance/inventory';
import { agentPath } from './shared/pagePaths';
import { CARD, ErrorCard, Loading } from './shared/ui';
import { useAsync } from './shared/useAsync';

/** The full response doesn't fit. Search every permitted agent, or page through its links. */
export default function FleetAgentDirectory({ fromFleet = false, filters, mine = false }: {
  fromFleet?: boolean; filters?: InventoryFilters; mine?: boolean;
}) {
  const [input, setInput] = useState('');
  const [query, setQuery] = useState('');
  const [after, setAfter] = useState('');
  const filterParams = filters ? searchFromFilters(filters) : {};
  const page = useAsync(() => fleetApi.agentsPage(query, after, { ...filterParams, ...(mine ? { mine: true } : {}) }),
    [query, after, JSON.stringify(filterParams), mine], 'Couldn’t load the agent directory.');
  const next = page.data?.next_after;
  return (
    <div className={`${CARD} p-5`}>
      <p className="text-sm text-slate-700 mb-4">
        {fromFleet ? 'This inventory is too large to rank on the Fleet page.' : 'This inventory is too large to load in one table.'}{' '}
        Search all agents you can view by name or ID, or browse them in pages of 25.
      </p>
      <form role="search" className="flex flex-wrap items-end gap-3" onSubmit={(e) => {
        e.preventDefault();
        setAfter('');
        setQuery(input.trim());
      }}>
        <label className="text-sm text-slate-700">Agent name or ID
          <input type="search" maxLength={128} value={input} onChange={(e) => setInput(e.target.value)}
            className="block rounded border border-slate-400 px-2 py-1 mt-1" />
        </label>
        <button type="submit" className="px-3 py-1 rounded border border-slate-400">Search</button>
      </form>
      {page.loading ? <Loading label="Loading agents…" /> : page.error ? (
        <ErrorCard title="Couldn’t load the agent directory" message={page.error} onRetry={page.reload} />
      ) : (
        <>
          <ul className="my-3 divide-y divide-slate-100">
            {page.data?.items.map((agent) => (
              <li key={agent.id} className="py-1">
                <Link to={agentPath(agent.id)} className="text-blue-700 underline break-all">{agent.name} · {agent.id}</Link>
              </li>
            ))}
          </ul>
          {!page.data?.items.length && <p className="my-3 text-sm">No agents match this search.</p>}
          <div className="flex gap-4">
            {after && <button type="button" onClick={() => setAfter('')} className="text-blue-700 underline">First page</button>}
            {next && <button type="button" onClick={() => setAfter(next)} className="text-blue-700 underline">Next page</button>}
          </div>
        </>
      )}
    </div>
  );
}
