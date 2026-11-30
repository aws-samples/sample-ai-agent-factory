// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { agentsApi, isRouteNotServed } from '../../../api/client';
import type { PostureRuntime } from '../../../api/client';
import { useUser } from '../../../contexts/UserContext';
import MaskedCode from '../../shared/MaskedCode';
import { isScoped } from '../../shared/readScope';
import { Badge, CARD, EmptyCard, ErrorCard, Field, Loading, TABLE_HEAD, TD, TH, formatDate } from '../../shared/ui';
import { useAsync } from '../../shared/useAsync';
import {
  POSTURE_DETAIL_NOTE,
  POSTURE_NOT_READABLE_HEADING,
  POSTURE_SCOPE_NOTE,
  POSTURE_STALE_NOTE,
  artifactText,
  authorizerText,
  maskImageAddress,
  networkModeText,
  notReadableText,
  resourcePolicyFact,
  sharedRoleNote,
  showsDetail,
  showsStatus,
  sourceCards,
  sourceKey,
  withheldText,
  type SourceCard,
} from './postureView';

const COUNT_TONE = { critical: 'text-rose-800', attention: 'text-amber-900' } as const;

/**
 * What the read knows of the Runtime itself. The role and the image are named only to a role
 * the API sends them to. `scoped` is true for a caller who reads by tenant.
 */
function RuntimeFacts({ runtime, detailsShown, scoped }: { runtime: PostureRuntime; detailsShown: boolean; scoped: boolean }) {
  // What a statement for every principal means depends on who authorizes a caller, so the two are read together.
  const policy = resourcePolicyFact(runtime.resource_policy_public, runtime.inbound_authorizer);
  const shared = sharedRoleNote(runtime, scoped);
  const role = (runtime.role_arn ?? '').trim();
  const image = (runtime.container_image ?? '').trim();
  const fromImage = sourceKey(runtime.artifact) === 'container';
  return (
    <div className={`${CARD} p-4`}>
      <h3 className="text-sm font-semibold text-slate-900 mb-3">The Runtime</h3>
      <dl className="grid grid-cols-1 lg:grid-cols-2 gap-x-8 gap-y-4">
        <Field className="lg:col-span-2" label="Runs as the role">
          {role ? <MaskedCode value={role} copyLabel="role ARN" /> : <span className="text-slate-600">{withheldText(detailsShown)}</span>}
          {shared && <span className="block text-xs text-slate-600 mt-1">{shared}</span>}
        </Field>
        <Field label="Deployed from">{artifactText(runtime.artifact)}</Field>
        <Field label="Network mode">{networkModeText(runtime.network_mode)}</Field>
        {fromImage && (
          <Field className="lg:col-span-2" label="Container image">
            {/* The registry's address holds an account id, which is masked. The tag and the digest are shown as they are. */}
            {image ? <MaskedCode value={image} copyLabel="container image" mask={maskImageAddress} /> : <span className="text-slate-600">{withheldText(detailsShown)}</span>}
          </Field>
        )}
        <Field className="lg:col-span-2" label="Caller authentication">{authorizerText(runtime.inbound_authorizer)}</Field>
        <Field className="lg:col-span-2" label="Resource policy">
          <span className={policy.alarming ? 'font-medium text-rose-800' : undefined}>{policy.text}</span>
          {policy.note && <span className="block text-xs text-slate-600 mt-1">{policy.note}</span>}
        </Field>
      </dl>
    </div>
  );
}

/** One security service: its state, what that means, and what it holds about this agent. It offers nothing to press. */
function Source({ card }: { card: SourceCard }) {
  const withStatus = showsStatus(card.items);
  return (
    <div className={`${CARD} overflow-hidden`}>
      <div className="p-4">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="text-sm font-semibold text-slate-900">{card.name}</h3>
          <Badge cls={card.badge.cls} label={card.badge.label} />
        </div>
        {card.lines.map((line, index) => (
          <p key={index} className="text-sm text-slate-600 mt-1">{line}</p>
        ))}
        {card.counts && (
          <>
            <p className="text-xs font-medium text-slate-700 mt-3">{card.wording.counts}</p>
            <dl className="mt-1 flex flex-wrap gap-3">
              {card.counts.map((cell) => (
                <div key={cell.key} className="rounded-lg border border-slate-200 px-3 py-2 min-w-[5.5rem]">
                  <dt className="text-[11px] uppercase tracking-wide text-slate-600 font-medium">{cell.label}</dt>
                  <dd className={`text-lg font-semibold tabular-nums mt-0.5 ${cell.tone ? COUNT_TONE[cell.tone] : 'text-slate-900'}`}>{cell.value}</dd>
                </div>
              ))}
            </dl>
          </>
        )}
      </div>
      {card.items.length > 0 && (
        // Nothing in this table takes focus, so the region does: it can scroll sideways on a narrow screen.
        <div className="overflow-x-auto border-t border-slate-100" tabIndex={0} role="region" aria-label={card.wording.items}>
          <table className="w-full text-sm">
            <caption className="sr-only">{card.wording.items}</caption>
            <thead className={TABLE_HEAD}>
              <tr>
                <th scope="col" className={TH}>Severity</th>
                <th scope="col" className={TH}>{card.wording.column}</th>
                {withStatus && <th scope="col" className={TH}>Status</th>}
                <th scope="col" className={TH}>Updated</th>
                <th scope="col" className={TH}>About</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {card.items.map((item) => (
                <tr key={item.key} className="align-top">
                  <td className={`${TD} text-slate-800 whitespace-nowrap`}>{item.severity}</td>
                  <td className={`${TD} min-w-[14rem]`}>
                    <span className="text-slate-800 break-words">{item.title}</span>
                    {item.type && <span className="block text-xs font-mono text-slate-600 break-all">{item.type}</span>}
                    {item.id && <span className="block text-xs font-mono text-slate-600 break-all">{item.id}</span>}
                  </td>
                  {withStatus && <td className={`${TD} text-slate-600`}>{item.status ?? 'Not said'}</td>}
                  <td className={`${TD} text-slate-600 whitespace-nowrap`}>{formatDate(item.updatedAt, 'Not known')}</td>
                  <td className={`${TD} text-slate-600`}>{item.matchedOn ?? 'Not said'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

/**
 * The security posture of one agent: what the security services of its account hold about it,
 * and which of them could be read at all. Read-only: no control on it changes anything, and a
 * service that is off is stated as off, never as clear.
 */
export default function PostureTab({ agentId }: { agentId: string }) {
  const { user } = useUser();
  const { data, loading, error, cause, reload } = useAsync(() => agentsApi.posture(agentId), [agentId], 'Failed to load the security posture.');
  if (loading) return <Loading label="Reading the security posture…" />;
  // Only a 404 for the route itself is an API that does not serve the view. One that names the
  // agent (it is no longer among what the caller is shown) is a failure, with the API's sentence.
  if (isRouteNotServed(cause)) {
    return <EmptyCard title="Security posture is not available here" body="The API of this deployment does not serve this view." />;
  }
  if (error || !data) {
    return <ErrorCard title="Couldn’t load the security posture" message={error ?? 'No data was returned.'} onRetry={reload} />;
  }

  const detailsShown = showsDetail(data);
  const unreadable = notReadableText(data);
  // The answer carries no scope of its own. A caller who reads by tenant is sent counts among
  // what that caller is shown, and the sentences beside them say so.
  const scoped = isScoped(user);
  const cards = sourceCards(data, scoped);

  return (
    <section aria-labelledby="posture-heading" className="space-y-4">
      <div className={`${CARD} p-4`}>
        <h2 id="posture-heading" className="text-sm font-semibold text-slate-900">Security posture</h2>
        <p className="text-sm text-slate-600 mt-1">{POSTURE_SCOPE_NOTE}</p>
        {!detailsShown && <p className="text-sm text-slate-600 mt-2">{POSTURE_DETAIL_NOTE}</p>}
        {data.assessed_at && (
          <p className="text-xs text-slate-600 mt-2">
            Assessed {formatDate(data.assessed_at)}. {POSTURE_STALE_NOTE}
          </p>
        )}
      </div>
      {unreadable && (
        <div className="rounded-xl border border-slate-300 bg-slate-50 p-4">
          <h3 className="text-sm font-semibold text-slate-900">{POSTURE_NOT_READABLE_HEADING}</h3>
          <p className="text-sm text-slate-800 mt-1">{unreadable}</p>
        </div>
      )}
      {data.runtime && <RuntimeFacts runtime={data.runtime} detailsShown={detailsShown} scoped={scoped} />}
      {cards.map((card) => (
        <Source key={card.key} card={card} />
      ))}
    </section>
  );
}
