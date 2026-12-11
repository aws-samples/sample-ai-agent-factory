// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { useRef, useState, type FormEvent } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { ApiRequestError, catalogApi, fleetApi, mcpServersApi } from '../api/client';
import type { McpServer } from '../api/client';
import { enforcementLabel } from '../components/governance/cedarPosture';
import PromotionCheckCard from '../components/governance/PromotionCheckCard';
import { PROPOSAL_EFFECT_NOTE, proposableKinds, type ProposalKind, type ProposalStart } from '../components/governance/proposalAccess';
import { proposalPath, toolGatewayPath } from '../components/shared/pagePaths';
import { withCause } from '../components/shared/sentence';
import { CARD, EmptyCard, ErrorCard, Loading, Page, PageHeader } from '../components/shared/ui';
import { useAsync } from '../components/shared/useAsync';
import { useUser } from '../contexts/UserContext';
import ActionFailurePanel from './ActionFailurePanel';
import { REASON_MAX, REASON_MIN } from './decisionRules';
import { WORKSTREAM_NOT_FOUND_TITLE, classifyProposalFailure, proposalsApi } from './proposalsClient';
import {
  ACKNOWLEDGE_HINT,
  ACKNOWLEDGE_LABEL,
  DIRECTIONS,
  EMPTY_PROPOSAL,
  NOT_OFFERED_MODES_NOTE,
  PROPOSALS_SUBTITLE,
  WHO_DECIDES,
  WHO_PROPOSES,
  approvedTools,
  initialWorkstream,
  kindLabel,
  modeMismatch,
  proposableWorkstreams,
  proposalInput,
  proposalServerErrors,
  servedTools,
  startNote,
  validateProposal,
  withAcknowledgeRemedy,
  withDirection,
  withKind,
  withWorkstream,
  workstreamGateways,
  workstreamKey,
  workstreamOf,
  workstreamsOf,
  type Direction,
  type ProposalDraft,
  type ProposalErrors,
  type ProposalField,
  type TenantGateway,
  type ToolChoice,
  type Workstream,
} from './proposalView';
import { FORBIDDEN_TITLE, type ActionFailure } from './registrationsClient';
import { AUDIT_INCOMPLETE_NOTE } from './registrationView';

const INPUT = 'mt-1 w-full px-3 py-2 text-sm rounded-lg border border-slate-400 bg-white';
const PRIMARY = 'px-3.5 py-1.5 rounded-lg bg-blue-700 text-white text-sm font-medium hover:bg-blue-800 disabled:opacity-50';
const SECONDARY = 'px-3.5 py-1.5 rounded-lg bg-white border border-slate-300 text-slate-700 text-sm font-medium hover:bg-slate-50';
const LEGEND = 'text-sm font-semibold text-slate-900 px-1';

/** Said when the Tool Gateways could not be read, before the cause: the form still works without them. */
const GATEWAYS_UNREAD = 'The Tool Gateways could not be read, so their policy mode and the tools they serve are not shown here.';
/** Said when the tools catalog could not be read, before the cause. */
const TOOLS_UNREAD = 'The tools catalog could not be read, so no tool can be chosen to add.';

/** The kind the form starts with: the one the link asked for when the caller may propose it, else the only one there is. */
export function initialKind(asked: string | null, kinds: readonly ProposalKind[]): ProposalKind | '' {
  const wanted = kinds.find((kind) => kind === asked);
  return wanted ?? (kinds.length === 1 ? kinds[0] : '');
}

/**
 * The change of mode the form starts with, when the person came from a gateway of the
 * Workstream whose mode says which one it can be. Empty otherwise: the person chooses.
 */
export function initialDirection(gateways: readonly TenantGateway[], gatewayId: string | null | undefined): Direction | '' {
  const mode = gateways.find((gateway) => gateway.id === gatewayId)?.mode;
  return mode === 'log_only' ? 'promote' : mode === 'enforce' ? 'demote' : '';
}

function ToolChecks({
  legend,
  hint,
  choices,
  chosen,
  empty,
  note,
  onChange,
}: {
  legend: string;
  hint: string;
  choices: ToolChoice[];
  chosen: string[];
  /** Said in place of the list when there is nothing to choose from. */
  empty: string;
  /** A word after a tool's name, for example that a gateway of the Workstream serves it now. */
  note?: (toolId: string) => string | null;
  onChange: (next: string[]) => void;
}) {
  return (
    <fieldset className="mt-4 first:mt-0">
      <legend className="text-sm font-medium text-slate-800">{legend}</legend>
      <p className="text-xs text-slate-600 mt-0.5">{hint}</p>
      {choices.length === 0 ? (
        <p className="text-sm text-slate-600 mt-2">{empty}</p>
      ) : (
        <ul className="mt-2 grid grid-cols-1 sm:grid-cols-2 gap-x-6 gap-y-1.5">
          {choices.map((tool) => {
            const said = note?.(tool.toolId) ?? null;
            return (
              <li key={tool.toolId}>
                <label className="flex items-start gap-2 text-sm text-slate-800">
                  <input
                    type="checkbox"
                    className="mt-0.5"
                    checked={chosen.includes(tool.toolId)}
                    onChange={(e) => onChange(e.target.checked ? [...chosen, tool.toolId] : chosen.filter((id) => id !== tool.toolId))}
                  />
                  <span className="min-w-0 break-words">
                    {tool.name}
                    {tool.name !== tool.toolId && <span className="block text-xs text-slate-600 font-mono break-all">{tool.toolId}</span>}
                    {said && <span className="block text-xs text-slate-600">{said}</span>}
                  </span>
                </label>
              </li>
            );
          })}
        </ul>
      )}
    </fieldset>
  );
}

function FormBody({
  kinds,
  workstreams,
  gateways,
  gatewaysError,
  start,
  askedKind,
}: {
  kinds: ProposalKind[];
  workstreams: Workstream[];
  /** Null when the Tool Gateways could not be read. */
  gateways: McpServer[] | null;
  gatewaysError: string | null;
  start: ProposalStart;
  askedKind: string | null;
}) {
  const navigate = useNavigate();
  const tools = useAsync(() => catalogApi.tools(), [], 'Failed to load the tools catalog.');
  const [draft, setDraft] = useState<ProposalDraft>(() => {
    const chosen = initialWorkstream(workstreams, start, gateways);
    return {
      ...EMPTY_PROPOSAL,
      kind: initialKind(askedKind, kinds),
      workstream: chosen,
      direction: initialDirection(workstreamGateways(gateways, workstreamOf(chosen)).gateways, start.gatewayId),
    };
  });
  const [errors, setErrors] = useState<ProposalErrors>({});
  const [failure, setFailure] = useState<ActionFailure | null>(null);
  const [saving, setSaving] = useState(false);
  const [auditGap, setAuditGap] = useState<{ requestId: string; proposalId: string } | null>(null);
  const summaryRef = useRef<HTMLDivElement>(null);

  /** Applies a change to the draft as it is held, and lets go of the errors of the fields it touched. */
  const change = (next: (held: ProposalDraft) => ProposalDraft, cleared: ProposalField[]) => {
    setDraft(next);
    setErrors((e) => {
      const kept = { ...e };
      for (const field of cleared) delete kept[field];
      return kept;
    });
  };

  // The gateways and the tools shown are the ones the API checks the proposal against: those
  // of the chosen Workstream, where the API says which Workstream a gateway is of.
  const workstream = workstreamOf(draft.workstream);
  const tenantId = workstream?.tenantId ?? '';
  const ofWorkstream = workstreamGateways(gateways, workstream);
  const subject = ofWorkstream.scope === 'workstream' ? `Workstream ${draft.workstream}` : `tenant ${tenantId}`;
  const owner = ofWorkstream.scope === 'workstream' ? 'Workstream' : 'tenant';
  // The gateway the person came from stands first among the checks.
  const logging = ofWorkstream.gateways.filter((g) => g.mode === 'log_only').sort((a, b) => Number(b.id === start.gatewayId) - Number(a.id === start.gatewayId));
  const mismatch = modeMismatch(draft.direction, ofWorkstream.gateways, ofWorkstream.scope);
  const served = servedTools(gateways, workstream);
  const servedIds = new Set(served.map((tool) => tool.toolId));
  const note = startNote(workstreams, start);
  const addable = approvedTools(tools.data);
  const errorCount = Object.keys(errors).length;

  const onSubmit = async (event: FormEvent) => {
    event.preventDefault();
    setFailure(null);
    setAuditGap(null);
    const found = validateProposal(draft);
    setErrors(found);
    const input = proposalInput(draft);
    if (Object.keys(found).length > 0 || !input) {
      summaryRef.current?.focus();
      return;
    }
    setSaving(true);
    try {
      const created = await proposalsApi.create(input);
      const proposalId = created?.proposal_id ?? '';
      if (created?.audit_complete === false) {
        // Stay here so that the reference can be read; the proposal itself was recorded.
        setAuditGap({ requestId: created.request_id ?? '', proposalId });
        summaryRef.current?.focus();
      } else {
        navigate(proposalId ? proposalPath(proposalId) : '/proposals');
      }
    } catch (err) {
      // A validation error is tied to its field; whatever names no field is shown above the form.
      const fields = err instanceof ApiRequestError && err.status === 422 ? proposalServerErrors(err.detail) : null;
      if (fields) {
        const { other, ...byField } = fields;
        setErrors(byField);
        const unplaced = other.length > 0 ? other : Object.keys(byField).length === 0 ? [err instanceof Error ? err.message : ''] : [];
        setFailure(
          unplaced.length > 0
            ? { kind: 'validation', title: 'The API did not accept this proposal', message: '', hint: null, requestId: null, fieldErrors: {}, otherErrors: unplaced.filter(Boolean) }
            : null,
        );
      } else {
        // A 404 here is about the Workstream: no proposal exists yet that could be "not found".
        setFailure(withAcknowledgeRemedy(classifyProposalFailure(err, 'The proposal could not be made', WORKSTREAM_NOT_FOUND_TITLE)));
      }
      summaryRef.current?.focus();
    } finally {
      setSaving(false);
    }
  };

  return (
    <>
      <div ref={summaryRef} tabIndex={-1} className="space-y-3 mb-4 outline-none">
        {errorCount > 0 && (
          <div className="rounded-xl border border-red-200 bg-red-50 p-4" role="alert">
            <p className="text-sm font-semibold text-red-800">{errorCount === 1 ? '1 field needs attention.' : `${errorCount} fields need attention.`}</p>
          </div>
        )}
        <ActionFailurePanel failure={failure} />
        {auditGap && (
          <p className="text-sm text-amber-900 bg-amber-50 border border-amber-200 rounded-lg px-3 py-2" role="alert">
            The proposal was recorded. {AUDIT_INCOMPLETE_NOTE}
            {auditGap.requestId && (
              <>
                {' '}Reference: <span className="font-mono break-all">{auditGap.requestId}</span>.
              </>
            )}{' '}
            <Link to={auditGap.proposalId ? proposalPath(auditGap.proposalId) : '/proposals'} className="text-blue-700 hover:underline">
              Open the proposal
            </Link>
          </p>
        )}
      </div>

      {note && <p className="text-sm text-slate-700 bg-slate-100 rounded-lg px-3 py-2 mb-4" role="status">{note}</p>}

      <form onSubmit={onSubmit} noValidate className="space-y-5">
        <fieldset className={`${CARD} p-5`}>
          <legend className={LEGEND}>What to change</legend>
          <div className="space-y-2" role="radiogroup" aria-label="What to change" aria-invalid={errors.kind ? true : undefined} aria-describedby={errors.kind ? 'proposal-kind-error' : undefined}>
            {kinds.map((kind) => (
              <label key={kind} className="flex items-start gap-2 text-sm text-slate-800">
                <input
                  type="radio"
                  name="proposal-kind"
                  className="mt-0.5"
                  checked={draft.kind === kind}
                  onChange={() => change((held) => withKind(held, kind), ['kind', 'direction', 'tools'])}
                />
                <span>{kindLabel(kind)}</span>
              </label>
            ))}
          </div>
          {errors.kind && <p id="proposal-kind-error" className="text-xs text-red-700 mt-2">{errors.kind}</p>}

          <label htmlFor="proposal-workstream" className="block text-sm font-medium text-slate-800 mt-4">
            Workstream <span className="text-slate-600 font-normal">(required)</span>
          </label>
          <select
            id="proposal-workstream"
            className={`${INPUT} max-w-md`}
            value={draft.workstream}
            aria-required
            aria-invalid={errors.workstream ? true : undefined}
            aria-describedby={`proposal-workstream-hint${errors.workstream ? ' proposal-workstream-error' : ''}`}
            // What belonged to the Workstream before is let go: the tools to remove, and the acknowledgement of its check.
            onChange={(e) => change((held) => withWorkstream(held, e.target.value), ['workstream', 'tools'])}
          >
            <option value="">Choose…</option>
            {workstreams.map((w) => (
              <option key={workstreamKey(w)} value={workstreamKey(w)}>
                {workstreamKey(w)}
                {w.environments.length > 0 ? ` (${w.environments.join(', ')})` : ''}
              </option>
            ))}
          </select>
          <p id="proposal-workstream-hint" className="text-xs text-slate-600 mt-1">
            A tenant and an agent id of the cell configuration, with the environments of its cells. The change is for every cell of the Workstream.
          </p>
          {errors.workstream && <p id="proposal-workstream-error" className="text-xs text-red-700 mt-1">{errors.workstream}</p>}
        </fieldset>

        {draft.kind === 'policy_mode' && (
          <fieldset className={`${CARD} p-5`}>
            <legend className={LEGEND}>Change of the policy mode</legend>
            <div className="space-y-2" role="radiogroup" aria-label="Change of the policy mode" aria-invalid={errors.direction ? true : undefined} aria-describedby={errors.direction ? 'proposal-direction-error' : undefined}>
              {(Object.keys(DIRECTIONS) as Direction[]).map((direction) => (
                <label key={direction} className="flex items-start gap-2 text-sm text-slate-800">
                  <input
                    type="radio"
                    name="proposal-direction"
                    className="mt-0.5"
                    checked={draft.direction === direction}
                    onChange={() => change((held) => withDirection(held, direction), ['direction'])}
                  />
                  <span>
                    {DIRECTIONS[direction].label}
                    <span className="block text-xs text-slate-600">{DIRECTIONS[direction].effect}</span>
                  </span>
                </label>
              ))}
            </div>
            {errors.direction && <p id="proposal-direction-error" className="text-xs text-red-700 mt-2">{errors.direction}</p>}
            <p className="text-xs text-slate-600 mt-3">{NOT_OFFERED_MODES_NOTE}</p>

            {gatewaysError !== null ? (
              <p className="text-sm text-slate-700 mt-3">{withCause(GATEWAYS_UNREAD, gatewaysError)}</p>
            ) : tenantId && ofWorkstream.gateways.length === 0 ? (
              <p className="text-sm text-slate-700 mt-3">
                No Tool Gateway of {subject} is read by the portal, so its policy mode is not known here. A change of mode is refused for a Workstream that has none.
              </p>
            ) : (
              ofWorkstream.gateways.length > 0 && (
                <div className="mt-3">
                  {/* Not a heading: the form's parts are named by their legends. */}
                  <p className="text-xs font-semibold text-slate-800">Tool Gateways of {subject}, as the portal reads them now</p>
                  <ul className="mt-1 text-sm text-slate-700 space-y-0.5">
                    {ofWorkstream.gateways.map((gateway) => (
                      <li key={gateway.id}>
                        {/* Underlined: the link stands inside a sentence, and is told from it by more than its colour. */}
                        <Link to={`${toolGatewayPath(gateway.id)}?tab=policies`} className="text-blue-700 underline">{gateway.name}</Link>
                        {gateway.environment ? ` (${gateway.environment})` : ''}: {enforcementLabel(gateway.mode)}
                      </li>
                    ))}
                  </ul>
                </div>
              )
            )}
            {mismatch && <p className="text-sm text-amber-900 bg-amber-50 border border-amber-200 rounded-lg px-3 py-2 mt-3">{mismatch}</p>}

            {draft.direction === 'promote' && (
              <div className="mt-4 space-y-3">
                {logging.map((gateway) => (
                  <PromotionCheckCard key={gateway.id} gatewayId={gateway.id} headingId={`proposal-check-${gateway.id}`} subject={gateway.name} />
                ))}
                <label className="flex items-start gap-2 text-sm text-slate-800">
                  <input
                    type="checkbox"
                    className="mt-0.5"
                    checked={draft.acknowledgeDenies}
                    aria-describedby="proposal-acknowledge-hint"
                    onChange={(e) => change((held) => ({ ...held, acknowledgeDenies: e.target.checked }), [])}
                  />
                  <span>{ACKNOWLEDGE_LABEL}</span>
                </label>
                <p id="proposal-acknowledge-hint" className="text-xs text-slate-600">{ACKNOWLEDGE_HINT}</p>
              </div>
            )}
          </fieldset>
        )}

        {draft.kind === 'tool_subscription' && (
          <fieldset className={`${CARD} p-5`} aria-describedby={errors.tools ? 'proposal-tools-error' : undefined}>
            <legend className={LEGEND}>Change of tool subscriptions</legend>
            {tools.loading ? (
              <Loading label="Loading the tools catalog…" />
            ) : (
              <ToolChecks
                legend="Tools to add"
                hint="The approved tools of the tools catalog. A tool that is not approved there cannot be added."
                choices={addable}
                chosen={draft.add}
                empty={tools.error ? withCause(TOOLS_UNREAD, tools.error) : 'The tools catalog holds no approved tool.'}
                note={(toolId) => (servedIds.has(toolId) ? `A Tool Gateway of this ${owner} serves it now.` : null)}
                onChange={(add) => change((held) => ({ ...held, add }), ['tools'])}
              />
            )}
            <ToolChecks
              legend="Tools to remove"
              hint={`The catalog tools a Tool Gateway of this ${owner} serves now. A tool that no gateway of the Workstream serves cannot be removed.`}
              choices={served}
              chosen={draft.remove}
              empty={
                gatewaysError !== null
                  ? withCause(GATEWAYS_UNREAD, gatewaysError)
                  : tenantId
                    ? `No Tool Gateway of ${subject} that the portal reads serves a catalog tool.`
                    : 'Choose a Workstream to see the tools its Tool Gateways serve.'
              }
              onChange={(remove) => change((held) => ({ ...held, remove }), ['tools'])}
            />
            {errors.tools && <p id="proposal-tools-error" className="text-xs text-red-700 mt-3">{errors.tools}</p>}
          </fieldset>
        )}

        <fieldset className={`${CARD} p-5`}>
          <legend className={LEGEND}>Reason</legend>
          <label htmlFor="proposal-reason" className="block text-sm font-medium text-slate-800">
            Why the change is wanted <span className="text-slate-600 font-normal">(required)</span>
          </label>
          <textarea
            id="proposal-reason"
            rows={3}
            className={INPUT}
            value={draft.reason}
            maxLength={REASON_MAX}
            aria-required
            aria-invalid={errors.reason ? true : undefined}
            aria-describedby={`proposal-reason-hint${errors.reason ? ' proposal-reason-error' : ''}`}
            onChange={(e) => change((held) => ({ ...held, reason: e.target.value }), ['reason'])}
          />
          <p id="proposal-reason-hint" className="text-xs text-slate-600 mt-1">
            {REASON_MIN} to {REASON_MAX} characters. It is recorded with the proposal and shown to the person who decides.
          </p>
          {errors.reason && <p id="proposal-reason-error" className="text-xs text-red-700 mt-1">{errors.reason}</p>}
        </fieldset>

        <p className="text-sm text-slate-600">{WHO_DECIDES}</p>
        <div className="flex items-center gap-2">
          <button type="submit" className={PRIMARY} disabled={saving}>
            {saving ? 'Sending…' : 'Propose the change'}
          </button>
          <Link to="/proposals" className={SECONDARY}>Cancel</Link>
        </div>
      </form>
    </>
  );
}

/**
 * The form that makes a proposal. It reads the cells the caller is shown (of them, the
 * Workstreams of the tenants the caller acts for are the ones a change can be proposed for)
 * and the Tool Gateways (their policy mode and the tools they serve), and makes one write: the
 * proposal. Nothing is changed by it, and nothing by its approval.
 */
export default function ProposalForm() {
  const { user } = useUser();
  const [params] = useSearchParams();
  const kinds = proposableKinds(user);
  const cells = useAsync(() => fleetApi.health(), [], 'Failed to load the Workstream cells.');
  const gateways = useAsync(() => mcpServersApi.list(), [], 'Failed to load the tool gateways.');
  // Only the Workstreams of the tenants the caller acts for: the API answers a proposal for any other as for one that does not exist.
  const workstreams = proposableWorkstreams(workstreamsOf(cells.data?.cells), user);
  const start: ProposalStart = { tenantId: params.get('tenant'), agentRef: params.get('agent'), gatewayId: params.get('gateway') };

  return (
    <Page wide={false}>
      <Link to="/proposals" className="text-xs text-slate-600 hover:text-slate-800">← Proposals</Link>
      <div className="mt-2">
        <PageHeader title="Propose a change" subtitle={PROPOSALS_SUBTITLE} />
      </div>
      <p className="text-sm text-slate-700 bg-slate-100 rounded-lg px-3 py-2 mb-4">{PROPOSAL_EFFECT_NOTE}</p>

      {kinds.length === 0 ? (
        <ErrorCard title={FORBIDDEN_TITLE} message={`Proposing a change needs the authority to propose, which you do not hold. ${WHO_PROPOSES}`} />
      ) : cells.loading || gateways.loading ? (
        <Loading label="Loading the Workstreams…" />
      ) : cells.error ? (
        <ErrorCard title="Couldn’t load the Workstreams" message={cells.error} onRetry={cells.reload} />
      ) : workstreams.length === 0 ? (
        <EmptyCard
          title="No Workstream is listed for you"
          body="A change is proposed for a Workstream cell of a tenant you act for. No such cell is shown to you, so there is nothing to propose a change for."
        />
      ) : (
        <FormBody
          kinds={kinds}
          workstreams={workstreams}
          gateways={gateways.error ? null : (gateways.data ?? [])}
          gatewaysError={gateways.error}
          start={start}
          askedKind={params.get('kind')}
        />
      )}
    </Page>
  );
}
