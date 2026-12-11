// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { fleetApi, isNotFound } from '../api/client';
import { useUser } from '../contexts/UserContext';
import { resolveTenantName } from './governance/tenantUi';
import { SHARED_ACCOUNTS_INTRO, SHARED_ACCOUNTS_UNREAD, sharedAccountRows } from './sharedAccountsView';
import { withCause } from './shared/sentence';
import { Badge, CARD, ErrorCard, formatDate } from './shared/ui';
import { useAsync } from './shared/useAsync';

/**
 * "Shared accounts" on the fleet page: each account several tenants share, its tenants, and
 * whether the tenant-tag guard was found on it. Read-only, and the state is reported only: it
 * changes nothing about who may act.
 *
 * The section is absent while it loads, against an API that does not serve it (404), and when
 * no account is shared. Any other failure says that the guard's state is not known; it is
 * never shown as verified.
 */
export default function SharedAccountsCard() {
  const { user } = useUser();
  const { data, loading, error, cause, reload } = useAsync(() => fleetApi.sharedAccounts(), [], 'Failed to load the shared accounts.');
  if (loading || isNotFound(cause)) return null;
  const rows = error ? [] : sharedAccountRows(data);
  if (!error && rows.length === 0) return null;

  return (
    <section aria-labelledby="fleet-shared-accounts" className="mb-8">
      <h2 id="fleet-shared-accounts" className="text-base font-semibold text-slate-900">Shared accounts</h2>
      <p className="text-sm text-slate-600 mt-0.5 mb-3">{SHARED_ACCOUNTS_INTRO}</p>
      {error ? (
        <ErrorCard title="Couldn’t load the shared accounts" message={withCause(SHARED_ACCOUNTS_UNREAD, error)} onRetry={reload} />
      ) : (
        <ul className="grid grid-cols-1 lg:grid-cols-2 gap-3">
          {rows.map((row) => (
            <li key={row.key} className={`${CARD} p-4`}>
              <h3 className="text-sm font-semibold text-slate-900 break-words">
                {row.account} · {row.region}
              </h3>
              <dl className="mt-2 space-y-2">
                <div>
                  <dt className="text-[11px] uppercase tracking-wide text-slate-600 font-medium">Tenants</dt>
                  <dd className="mt-0.5 text-sm text-slate-700 break-words">
                    {row.tenants.length > 0 ? (
                      row.tenants.map((id) => resolveTenantName(id, user?.tenants) ?? id).join(', ')
                    ) : (
                      <span className="text-slate-600">Not said</span>
                    )}
                  </dd>
                </div>
                <div>
                  <dt className="text-[11px] uppercase tracking-wide text-slate-600 font-medium">Tenant-tag guard</dt>
                  <dd className="mt-0.5 text-sm text-slate-700">
                    <Badge cls={`${row.guard.cls} whitespace-nowrap`} label={row.guard.label} />
                    {row.guard.lines.map((line, index) => (
                      <span key={index} className="block mt-1 break-words">{line}</span>
                    ))}
                    {row.guard.checkedAt && <span className="block mt-1 text-xs text-slate-600">Checked {formatDate(row.guard.checkedAt)}.</span>}
                  </dd>
                </div>
              </dl>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
