// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { useEffect, useId, useRef, useState, type FormEvent, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { catalogApi, isNotFound } from '../api/client';
import { useAuth } from '../auth/AuthContext';
import {
  catalogDay,
  defaultVersion,
  findPath,
  versionOptions,
} from '../components/developer/goldenPathView';
import { saveFile } from '../components/shared/download';
import { withCause } from '../components/shared/sentence';
import { CARD, CopyButton, Loading, Page, PageHeader } from '../components/shared/ui';
import { useAsync } from '../components/shared/useAsync';
import { userLabel } from '../components/userLabel';
import { useFeatures } from '../config/features';
import { useUser } from '../contexts/UserContext';
import {
  EMPTY_ONBOARDING,
  NEXT_STEPS,
  NOTHING_CREATED_NOTE,
  ONBOARDING_DATA_CLASSIFICATIONS,
  ONBOARDING_LABEL,
  ONBOARDING_LENGTHS,
  ONBOARDING_RISK_CLASSES,
  ONBOARDING_STATE_KEY,
  SCAFFOLD_KINDS,
  buildOnboarding,
  catalogKind,
  pullRequestLinkNote,
  validateOnboarding,
  type OnboardingDraft,
  type OnboardingErrors,
  type OnboardingField,
  type OnboardingResult,
} from './intake';

const INPUT = 'mt-1 w-full px-3 py-2 text-sm rounded-lg border border-slate-400 bg-white disabled:bg-slate-100 disabled:text-slate-600';
const PRIMARY = 'px-3.5 py-1.5 rounded-lg bg-blue-700 text-white text-sm font-medium hover:bg-blue-800 disabled:opacity-50';
const SECONDARY = 'px-3.5 py-1.5 rounded-lg bg-white border border-slate-300 text-slate-700 text-sm font-medium hover:bg-slate-50';

const SUBTITLE =
  'Describe the agent you want to onboard. The portal turns your answers into a descriptor file, the command that scaffolds the repository and the text of a pull request.';
/** Said when the golden-path catalog could not be read, before the cause. */
const CATALOG_UNREAD = 'The golden-path catalog could not be read, so enter the golden path and its version by hand.';

function FieldShell({
  field,
  errors,
  required,
  hint,
  children,
}: {
  field: OnboardingField;
  errors: OnboardingErrors;
  required?: boolean;
  hint?: string;
  children: (ids: { id: string; describedBy: string | undefined; invalid: boolean }) => ReactNode;
}) {
  const id = useId();
  const error = errors[field];
  const describedBy = [hint ? `${id}-hint` : null, error ? `${id}-error` : null].filter(Boolean).join(' ') || undefined;
  return (
    <div>
      <label htmlFor={id} className="block text-sm font-medium text-slate-800">
        {ONBOARDING_LABEL[field]}
        {required && <span className="text-slate-600 font-normal"> (required)</span>}
      </label>
      {children({ id, describedBy, invalid: !!error })}
      {hint && <p id={`${id}-hint`} className="text-xs text-slate-600 mt-1">{hint}</p>}
      {error && <p id={`${id}-error`} className="text-xs text-red-700 mt-1">{error}</p>}
    </div>
  );
}

function CopyRow({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <p className="text-xs font-medium text-slate-700">{label}</p>
      <div className="mt-1 flex items-start gap-1.5">
        <pre className="flex-1 min-w-0 text-xs font-mono bg-slate-50 border border-slate-200 rounded-lg p-3 overflow-x-auto text-slate-800 whitespace-pre-wrap break-words">{value}</pre>
        <CopyButton value={value} label={label.toLowerCase()} />
      </div>
    </div>
  );
}

function Result({
  result,
  governedActions,
  repositoryProblems,
}: {
  result: OnboardingResult;
  governedActions: boolean;
  /** Why the repository the deployment names cannot be used, when it names one that cannot. */
  repositoryProblems: readonly string[];
}) {
  const linkNote = pullRequestLinkNote(result.pullRequestLink, repositoryProblems);
  return (
    <section aria-labelledby="onboarding-result" className={`${CARD} p-5 space-y-4`}>
      <div>
        <h2 id="onboarding-result" className="text-sm font-semibold text-slate-900">Your onboarding request</h2>
        <p className="text-sm text-slate-600 mt-1">{NOTHING_CREATED_NOTE}</p>
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          className={PRIMARY}
          onClick={() => saveFile(new Blob([result.descriptorJson], { type: 'application/json' }), result.filename)}
        >
          Download descriptor
        </button>
        {result.pullRequestUrl && (
          <a href={result.pullRequestUrl} target="_blank" rel="noopener noreferrer" className={SECONDARY}>
            Open pull request in the repository (new tab)
          </a>
        )}
        {governedActions && (
          <Link to="/registrations/new" state={{ [ONBOARDING_STATE_KEY]: result.registrationPrefill }} className={SECONDARY}>
            Start the registration
          </Link>
        )}
      </div>
      {linkNote ? (
        <p className="text-sm text-slate-700 bg-slate-100 rounded-lg px-3 py-2">{linkNote}</p>
      ) : (
        <p className="text-xs text-slate-600">
          The link opens the repository’s own new-file page with the path and the descriptor filled in. Commit it to a new branch there and
          open the pull request; paste the text below as its description. If the page opens empty, download the descriptor and add it by hand.
        </p>
      )}

      <CopyRow label={`Descriptor, to add as ${result.path}`} value={result.descriptorJson} />
      <CopyRow label="Pull request text" value={result.pullRequestText} />
      <CopyRow label="Command that scaffolds the agent repository" value={result.initCommand} />
      <CopyRow label="Arguments the Workload pipeline passes to publish_agent_record.py" value={result.publishArguments} />

      <div>
        <h3 className="text-xs font-semibold text-slate-800">What happens next</h3>
        <ol className="mt-1 list-decimal list-inside space-y-1 text-sm text-slate-700">
          {NEXT_STEPS.map((step) => (
            <li key={step}>{step}</li>
          ))}
        </ol>
        {governedActions && (
          <p className="text-xs text-slate-600 mt-2">
            “Start the registration” opens the registration form with these answers filled in. A registration is still saved, submitted and
            approved there, by the people who hold those authorities.
          </p>
        )}
      </div>
    </section>
  );
}

/**
 * The onboarding intake. It makes one read (the golden-path catalog) and no write: the result
 * is built in the browser and handed to the person as a file, a command and text.
 */
export default function Onboarding() {
  const { user } = useUser();
  const { user: authUser } = useAuth();
  const { governedActions, onboardingRepository, onboardingRepositoryProblems } = useFeatures();
  const catalogRead = useAsync(() => catalogApi.goldenPaths(), [], 'Failed to load the golden-path catalog.');
  // Without a catalog (an API that does not serve it, or a failed read) the golden path is free text.
  const catalog = catalogRead.data && catalogRead.data.paths.length > 0 ? catalogRead.data : null;

  const tenants = user?.tenants ?? [];
  const [draft, setDraft] = useState<OnboardingDraft>(() => ({ ...EMPTY_ONBOARDING, tenantId: tenants.length === 1 ? tenants[0].id : '' }));
  const [errors, setErrors] = useState<OnboardingErrors>({});
  const [result, setResult] = useState<OnboardingResult | null>(null);
  const summaryRef = useRef<HTMLDivElement>(null);
  const resultRef = useRef<HTMLDivElement>(null);
  const tenantListId = useId();
  // What was prepared appears below the form: move there, so that it is read next.
  useEffect(() => {
    if (result) resultRef.current?.focus();
  }, [result]);
  // The label the portal shows for the caller. "Signed in" is what it says when it knows none.
  const label = userLabel(user, authUser);
  const requestedBy = label === 'Signed in' ? '' : label;

  const set = (changes: Partial<OnboardingDraft>) => {
    setDraft((d) => ({ ...d, ...changes }));
    // What was prepared describes the previous answers; it is built again on the next submit.
    setResult(null);
    setErrors((e) => {
      const next = { ...e };
      for (const field of Object.keys(changes) as OnboardingField[]) delete next[field];
      return next;
    });
  };

  const onSubmit = (event: FormEvent) => {
    event.preventDefault();
    const found = validateOnboarding(draft, catalog);
    setErrors(found);
    if (Object.keys(found).length > 0) {
      setResult(null);
      summaryRef.current?.focus();
      return;
    }
    setResult(buildOnboarding(draft, catalog, onboardingRepository ?? null, { requestedBy, now: new Date() }));
  };

  const text = (field: Exclude<OnboardingField, 'riskClass' | 'dataClassification' | 'kind'>, opts: { required?: boolean; hint?: string; maxLength?: number; multiline?: boolean; list?: string } = {}) => (
    <FieldShell field={field} errors={errors} required={opts.required} hint={opts.hint}>
      {({ id, describedBy, invalid }) =>
        opts.multiline ? (
          <textarea
            id={id}
            rows={4}
            className={INPUT}
            value={draft[field]}
            maxLength={opts.maxLength}
            aria-required={opts.required || undefined}
            aria-invalid={invalid || undefined}
            aria-describedby={describedBy}
            onChange={(e) => set({ [field]: e.target.value })}
          />
        ) : (
          <input
            id={id}
            type="text"
            className={INPUT}
            value={draft[field]}
            maxLength={opts.maxLength}
            list={opts.list}
            autoComplete="off"
            spellCheck={false}
            aria-required={opts.required || undefined}
            aria-invalid={invalid || undefined}
            aria-describedby={describedBy}
            onChange={(e) => set({ [field]: e.target.value })}
          />
        )
      }
    </FieldShell>
  );

  const choice = (field: 'riskClass' | 'dataClassification' | 'kind', options: readonly string[], opts: { disabled?: boolean; hint?: string; value?: string } = {}) => (
    <FieldShell field={field} errors={errors} required hint={opts.hint}>
      {({ id, describedBy, invalid }) => (
        <select
          id={id}
          className={INPUT}
          value={opts.value ?? draft[field]}
          disabled={opts.disabled}
          aria-required
          aria-invalid={invalid || undefined}
          aria-describedby={describedBy}
          onChange={(e) => set({ [field]: e.target.value })}
        >
          <option value="">Choose…</option>
          {options.map((o) => (
            <option key={o} value={o}>{o}</option>
          ))}
        </select>
      )}
    </FieldShell>
  );

  const path = findPath(catalog, draft.goldenPathName);
  const kindFromCatalog = catalogKind(catalog, draft.goldenPathName);
  const errorCount = Object.keys(errors).length;

  return (
    <Page wide={false}>
      <PageHeader title="Onboard an agent" subtitle={SUBTITLE} />
      <p className="text-sm text-slate-700 bg-slate-100 rounded-lg px-3 py-2 mb-4">{NOTHING_CREATED_NOTE}</p>

      <div ref={summaryRef} tabIndex={-1} className="space-y-3 mb-4 outline-none">
        {errorCount > 0 && (
          <div className="rounded-xl border border-red-200 bg-red-50 p-4" role="alert">
            <p className="text-sm font-semibold text-red-800">
              {errorCount === 1 ? '1 field needs attention.' : `${errorCount} fields need attention.`}
            </p>
          </div>
        )}
      </div>

      {catalogRead.loading ? (
        <Loading label="Loading the golden-path catalog…" />
      ) : (
        <form onSubmit={onSubmit} noValidate className="space-y-5">
          <fieldset className={`${CARD} p-5`}>
            <legend className="text-sm font-semibold text-slate-900 px-1">Identity</legend>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
              {text('tenantId', { required: true, hint: 'Lower-case letters, digits and hyphens, starting with a letter.', list: tenants.length > 0 ? tenantListId : undefined })}
              {tenants.length > 0 && (
                <datalist id={tenantListId}>
                  {tenants.map((t) => (
                    <option key={t.id} value={t.id}>{t.name}</option>
                  ))}
                </datalist>
              )}
              {text('agentId', { required: true, hint: 'Lower-case letters, digits and hyphens, starting with a letter.' })}
              {text('workstreamId', { hint: 'Leave empty to use the tenant id, as the command does.' })}
            </div>
          </fieldset>

          <fieldset className={`${CARD} p-5`}>
            <legend className="text-sm font-semibold text-slate-900 px-1">Golden path</legend>
            {!catalog && (
              <p className="text-xs text-slate-600 mb-3">
                {isNotFound(catalogRead.cause)
                  ? 'The API of this deployment does not serve a golden-path catalog, so enter the golden path and its version by hand.'
                  : catalogRead.error
                    ? withCause(CATALOG_UNREAD, catalogRead.error)
                    : 'The golden-path catalog lists no golden path, so enter the golden path and its version by hand.'}
              </p>
            )}
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
              {catalog ? (
                <>
                  <FieldShell field="goldenPathName" errors={errors} required>
                    {({ id, describedBy, invalid }) => (
                      <select
                        id={id}
                        className={INPUT}
                        value={path ? draft.goldenPathName : ''}
                        aria-required
                        aria-invalid={invalid || undefined}
                        aria-describedby={describedBy}
                        onChange={(e) => set({ goldenPathName: e.target.value, goldenPathVersion: defaultVersion(findPath(catalog, e.target.value), catalogDay(catalog)), kind: '' })}
                      >
                        <option value="">Choose…</option>
                        {catalog.paths.map((p) => (
                          <option key={p.name} value={p.name}>{p.title ? `${p.title} (${p.name})` : p.name}</option>
                        ))}
                      </select>
                    )}
                  </FieldShell>
                  <FieldShell field="goldenPathVersion" errors={errors} required hint="A version whose support has ended, or that is not released yet, cannot be chosen.">
                    {({ id, describedBy, invalid }) => (
                      <select
                        id={id}
                        className={INPUT}
                        value={draft.goldenPathVersion}
                        disabled={!path}
                        aria-required
                        aria-invalid={invalid || undefined}
                        aria-describedby={describedBy}
                        onChange={(e) => set({ goldenPathVersion: e.target.value })}
                      >
                        <option value="">Choose…</option>
                        {versionOptions(path, catalogDay(catalog)).map((v) => (
                          <option key={v.version} value={v.version} disabled={!v.selectable}>{v.label}</option>
                        ))}
                      </select>
                    )}
                  </FieldShell>
                </>
              ) : (
                <>
                  {text('goldenPathName', { required: true, maxLength: ONBOARDING_LENGTHS.goldenPathName, hint: 'The name of the blueprint directory, for example agenticai-task-agent.' })}
                  {text('goldenPathVersion', { required: true, maxLength: ONBOARDING_LENGTHS.goldenPathVersion, hint: 'The version of the golden path, for example 1.0.0.' })}
                </>
              )}
              {choice('kind', SCAFFOLD_KINDS, {
                disabled: kindFromCatalog !== null,
                value: kindFromCatalog ?? draft.kind,
                hint: kindFromCatalog !== null ? 'Set by the golden path.' : 'What the command scaffolds.',
              })}
            </div>
          </fieldset>

          <fieldset className={`${CARD} p-5`}>
            <legend className="text-sm font-semibold text-slate-900 px-1">Ownership and purpose</legend>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
              {text('ownerGroup', { required: true, maxLength: ONBOARDING_LENGTHS.ownerGroup, hint: 'The team that will own and operate the agent.' })}
              {text('costCentre', { required: true, maxLength: ONBOARDING_LENGTHS.costCentre })}
              <div className="sm:col-span-2">
                {text('businessPurpose', { required: true, maxLength: ONBOARDING_LENGTHS.businessPurpose, multiline: true })}
              </div>
            </div>
          </fieldset>

          <fieldset className={`${CARD} p-5`}>
            <legend className="text-sm font-semibold text-slate-900 px-1">Classification</legend>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
              {choice('riskClass', ONBOARDING_RISK_CLASSES)}
              {choice('dataClassification', ONBOARDING_DATA_CLASSIFICATIONS)}
            </div>
          </fieldset>

          <div className="flex items-center gap-2">
            <button type="submit" className={PRIMARY}>Prepare the request</button>
            <span className="text-xs text-slate-600">
              {requestedBy ? `The descriptor names you as the requester: ${requestedBy}.` : 'Your name is not known to the portal, so the descriptor names no requester.'}
            </span>
          </div>
        </form>
      )}

      {result && (
        <div ref={resultRef} tabIndex={-1} className="mt-6 outline-none">
          <Result result={result} governedActions={governedActions} repositoryProblems={onboardingRepositoryProblems ?? []} />
        </div>
      )}
    </Page>
  );
}
