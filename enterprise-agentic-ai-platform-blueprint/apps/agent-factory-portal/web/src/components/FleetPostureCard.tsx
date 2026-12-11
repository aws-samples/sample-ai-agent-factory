// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { isNotFound, type FleetPosture, type FleetPostureAccount } from '../api/client';
import { useUser } from '../contexts/UserContext';
import { POSTURE_SOURCES_NOTE, postureAccountRows } from './fleetPostureView';
import { documentScoped, scopeWording } from './shared/readScope';
import { Badge, CARD, ErrorCard } from './shared/ui';
import { fleetRetry } from './fleetDashboard';
import type { AsyncState } from './shared/useAsync';

/**
 * "Posture sources" on the fleet page: for each account the portal reads, which security
 * services could be read there. Read-only, and it offers nothing to press but Retry.
 *
 * The section is absent while it loads, against an API that does not serve it (404), and when
 * the answer lists no account. Any other failure is shown as one, never taken for no posture.
 */
export default function FleetPostureCard({ posture }: { posture: AsyncState<FleetPosture | FleetPostureAccount[]> }) {
  const { user } = useUser();
  const { data, loading, error, cause, reload } = posture;
  if (loading || isNotFound(cause)) return null;
  // A document says what it covers; a bare list does not, and the profile stands in. The counts
  // of a scoped answer are counted among what the caller is shown, and are worded that way.
  const scoped = documentScoped(Array.isArray(data) ? null : data, user);
  const rows = error ? [] : postureAccountRows(data, scoped);
  if (!error && rows.length === 0) return null;

  return (
    <section aria-labelledby="fleet-posture" className="mb-8">
      <h2 id="fleet-posture" className="text-base font-semibold text-slate-900">Posture sources</h2>
      <p className="text-sm text-slate-600 mt-0.5 mb-3">
        {scopeWording('postureIntro', scoped)} {POSTURE_SOURCES_NOTE}
      </p>
      {error ? (
        <ErrorCard title="Couldn’t load the posture sources" message={error} onRetry={fleetRetry(cause, reload)} />
      ) : (
        <ul className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3">
          {rows.map((row) => (
            <li key={row.key} className={`${CARD} p-4`}>
              <h3 className="text-sm font-semibold text-slate-900 break-words">
                {row.account} · {row.region}
              </h3>
              {row.granted && <p className="text-xs text-slate-600 mt-0.5">{row.granted}</p>}
              <dl className="mt-3 space-y-1.5">
                {row.states.map((state) => (
                  <div key={state.key} className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
                    <dt className="text-sm text-slate-700">{state.name}</dt>
                    <dd>
                      <Badge cls={`${state.badge.cls} whitespace-nowrap`} label={state.badge.label} />
                    </dd>
                    {/* Why a source is off or could not be read, as the API says it: an operator needs the error code. */}
                    {state.detail && <dd className="basis-full text-xs text-slate-600 break-words">{state.detail}</dd>}
                  </div>
                ))}
              </dl>
              {row.findings && <p className="text-xs text-slate-600 mt-3">{row.findings}</p>}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
