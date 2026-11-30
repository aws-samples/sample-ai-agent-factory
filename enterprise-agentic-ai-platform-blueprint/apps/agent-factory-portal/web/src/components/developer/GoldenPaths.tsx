// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { Link } from 'react-router-dom';
import { catalogApi, isNotFound } from '../../api/client';
import type { GoldenPath, GoldenPathCatalog } from '../../api/client';
import { DataNotes } from '../governance/agent-tabs/ObsEmptyCard';
import { agentPath } from '../shared/pagePaths';
import { documentScoped } from '../shared/readScope';
import { Badge, CARD, EmptyCard, ErrorCard, Loading, Page, PageHeader, TABLE_HEAD, TD, TH } from '../shared/ui';
import { useAsync } from '../shared/useAsync';
import { useUser } from '../../contexts/UserContext';
import { adoptionView, basisNote, catalogDay, endOfSupportText, releasedText, versionOptions } from './goldenPathView';

const SUBTITLE =
  'The agent templates the platform publishes, with their versions and support windows, and how many agents declare each one.';

/** One golden path with its versions as they stand on `today`, the day the catalog speaks of. */
function PathCard({ path, today }: { path: GoldenPath; today: string }) {
  const headingId = `golden-path-${path.name}`;
  const options = versionOptions(path, today);
  return (
    <section aria-labelledby={headingId} className={`${CARD} overflow-hidden`}>
      <div className="p-5">
        <h2 id={headingId} className="text-sm font-semibold text-slate-900">{path.title || path.name}</h2>
        <p className="text-xs font-mono text-slate-600 break-all mt-0.5">{path.name}</p>
        <p className="text-sm text-slate-600 mt-2">
          {[path.framework ? `Framework: ${path.framework}` : null, path.best_fit ? `Best fit: ${path.best_fit}` : null, path.kind ? `Kind: ${path.kind}` : null]
            .filter(Boolean)
            .join('. ') || 'No description published.'}
        </p>
        {path.directory && (
          <p className="text-xs text-slate-600 mt-1">
            In the repository: <span className="font-mono break-all">{path.directory}</span>
          </p>
        )}
      </div>
      {path.versions.length === 0 ? (
        <p className="px-5 pb-5 text-sm text-slate-600">No version is published for this golden path.</p>
      ) : (
        <div className="overflow-x-auto border-t border-slate-100">
          <table className="w-full text-sm">
            <thead className={TABLE_HEAD}>
              <tr>
                <th scope="col" className={TH}>Version</th>
                <th scope="col" className={TH}>Status</th>
                <th scope="col" className={TH}>Released</th>
                <th scope="col" className={TH}>End of support</th>
                <th scope="col" className={TH}>Agents declaring it</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {path.versions.map((version, i) => {
                // A version that is not released yet is said to be so, and is never the latest.
                const { chip, latest } = options[i];
                return (
                  <tr key={version.version}>
                    <td className={`${TD} font-mono text-xs text-slate-800`}>
                      {version.version}
                      {latest && <span className="ml-2 font-sans text-slate-600">Latest</span>}
                      {version.notes && <span className="block font-sans text-slate-600 mt-0.5">{version.notes}</span>}
                    </td>
                    <td className={TD}>
                      <Badge cls={chip.cls} label={chip.label} title={chip.hint} />
                    </td>
                    <td className={`${TD} text-slate-600`}>{releasedText(version, today)}</td>
                    <td className={`${TD} text-slate-600`}>{endOfSupportText(version)}</td>
                    <td className={`${TD} text-slate-600`}>{typeof version.agents === 'number' ? version.agents : 'Not known'}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

function Adoption({ catalog, scoped }: { catalog: GoldenPathCatalog; scoped: boolean }) {
  const view = adoptionView(catalog.adoption);
  if (!view) return null;
  const outside = catalog.adoption?.not_in_catalog ?? [];
  return (
    <section aria-labelledby="golden-path-adoption" className={`${CARD} p-5`}>
      <h2 id="golden-path-adoption" className="text-sm font-semibold text-slate-900">
        {scoped ? 'Adoption in your tenants' : 'Adoption'}
      </h2>
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 mt-3">
        {view.tiles.map((tile) => (
          <div key={tile.heading} className="rounded-lg border border-slate-200 p-4">
            <p className="text-xs uppercase tracking-wide text-slate-600 font-medium">{tile.heading}</p>
            <p className="text-2xl font-semibold text-slate-900 mt-1">{tile.figure}</p>
            <p className="text-xs text-slate-600 mt-1">{tile.basis}</p>
          </div>
        ))}
      </div>
      <dl className="flex flex-wrap gap-x-6 gap-y-2 mt-4">
        {view.classes.map((row) => (
          <div key={row.key}>
            <dt className="text-[11px] uppercase tracking-wide text-slate-600 font-medium">{row.label}</dt>
            <dd className="text-sm text-slate-800">{row.count}</dd>
          </div>
        ))}
      </dl>
      {outside.length > 0 && (
        <div className="mt-4">
          <h3 className="text-xs font-semibold text-slate-800">Agents that declare something the catalog does not list</h3>
          <ul className="mt-1 space-y-1 text-sm text-slate-700">
            {outside.map((row) => (
              <li key={row.agent_id}>
                <Link to={agentPath(row.agent_id)} className="text-blue-700 hover:underline">{row.name || row.agent_id}</Link>
                <span className="text-slate-600">
                  {' '}declares <span className="font-mono text-xs break-all">{row.declared?.name || 'no name'}</span> version{' '}
                  <span className="font-mono text-xs break-all">{row.declared?.version || 'not given'}</span>
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}
      <p className="text-xs text-slate-600 mt-4">{basisNote(catalog.basis)}</p>
    </section>
  );
}

/** The golden-path catalog: versions, support windows and adoption. Read-only. */
export default function GoldenPaths() {
  const { user } = useUser();
  const { data, loading, error, cause, reload } = useAsync(() => catalogApi.goldenPaths(), [], 'Failed to load the golden-path catalog.');

  return (
    <Page>
      <PageHeader title="Golden paths" subtitle={SUBTITLE}>
        <Link to="/onboarding" className="shrink-0 px-3.5 py-1.5 rounded-lg bg-white border border-slate-300 text-slate-700 text-sm font-medium hover:bg-slate-50">
          Onboard an agent
        </Link>
      </PageHeader>
      {loading ? (
        <Loading label="Loading the golden-path catalog…" />
      ) : isNotFound(cause) ? (
        // An API that does not serve the catalog answers 404: say so, and guess nothing.
        <EmptyCard
          title="The golden-path catalog is not available here"
          body="The API of this deployment does not serve a golden-path catalog, so versions, support windows and adoption cannot be shown."
        />
      ) : error || !data ? (
        <ErrorCard title="Couldn’t load the golden-path catalog" message={error ?? 'No data was returned.'} onRetry={reload} />
      ) : (
        <div className="space-y-5">
          <DataNotes notes={data.warnings ?? []} />
          <Adoption catalog={data} scoped={documentScoped(data, user)} />
          {data.paths.length === 0 ? (
            <EmptyCard title="No golden path is published" body="The catalog of this deployment lists no golden path." />
          ) : (
            data.paths.map((path) => <PathCard key={path.name} path={path} today={catalogDay(data)} />)
          )}
        </div>
      )}
    </Page>
  );
}
