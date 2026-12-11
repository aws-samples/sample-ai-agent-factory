// SPDX-License-Identifier: Apache-2.0
// Derived from Agentic Governance Platform (Apache-2.0); modified for the Agent Factory Portal.
import { useEffect, useRef } from 'react';
import { Link } from 'react-router-dom';
import { nodeContext } from './enrich';
import type { FlowNode, FlowEdge } from './layout';
import { governanceGraphApi, mcpServersApi } from '../../../api/client';
import type { PrincipalDetail, CedarPolicySet, McpServerKind } from '../../../api/client';
import { enforcementLabel, policyEffectChip } from '../cedarPosture';
import { NOT_READABLE, gatewayNotRead, policyCell, policyPanelNotes, referenceNote } from '../gatewayView';
import { identityStatusLabel, platformLabel } from '../platformLabels';
import { agentPath, toolGatewayPath } from '../../shared/pagePaths';
import { useAsync } from '../../shared/useAsync';
import { AgentAvatar, kindBadge, lifecycleBadge } from '../agentUi';

export type GraphSelection =
  | { kind: 'node'; node: FlowNode; edge?: undefined; sourceLabel?: undefined; targetLabel?: undefined }
  | {
      kind: 'edge';
      edge: FlowEdge;
      node?: undefined;

      sourceLabel?: string;
      targetLabel?: string;

      targetMcpRefId?: string;
      /** Set when the target is a gateway of a tenant the caller does not hold: what is shown of it. */
      targetReference?: string | null;
    };

const SECTION_TITLE =
  'text-[11px] uppercase tracking-wide text-slate-600 font-semibold mb-2';
const ROW = 'flex items-baseline justify-between gap-3 text-sm';
const ROW_KEY = 'text-slate-600 shrink-0';
const ROW_VAL = 'text-slate-800 font-medium text-right';
const CHIP =
  'inline-flex items-center px-2 py-0.5 rounded-md text-xs font-medium bg-slate-100 text-slate-600';

const LINK_CTA =
  'px-3.5 py-1.5 rounded-lg bg-blue-600 text-white text-sm font-medium hover:bg-blue-700 transition-colors';
const CLOSE_BTN =
  'px-3.5 py-1.5 rounded-lg bg-white border border-slate-300 text-slate-700 text-sm font-medium hover:bg-slate-50 transition-colors';

const NODE_TYPE_LABEL: Record<FlowNode['data']['nodeType'], string> = {
  user: 'User',
  group: 'Group',
  agent: 'Agent',
  mcp: 'Tool gateway',
};
const MCP_KINDS: ReadonlySet<string> = new Set<McpServerKind>(['gateway', 'runtime', 'standard']);

function meta(node: FlowNode, key: string): string {
  const v = node.data.metadata[key];
  return v == null ? '' : String(v);
}

/** Side panel describing the selected node or edge of the access graph. Read-only. */
export default function GraphDetailDrawer({
  selected,
  onClose,
}: {
  selected: GraphSelection | null;
  onClose: () => void;
}) {
  const closeRef = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    closeRef.current?.focus();
  }, [selected]);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        onClose();
      }
    };
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, [onClose]);

  if (!selected) return null;

  let headerAvatarName = '';
  let headerTitle = '';
  let headerBadge: { cls: string; label: string } | null = null;

  if (selected.kind === 'node') {
    const { data } = selected.node;
    headerAvatarName = data.label;
    headerTitle = data.label;
    if (data.nodeType === 'mcp') {
      const kindRaw = meta(selected.node, 'kind');
      headerBadge = MCP_KINDS.has(kindRaw) ? kindBadge(kindRaw as McpServerKind) : null;
    }
  } else {
    headerTitle = 'Access relationship';
    headerAvatarName = selected.sourceLabel ?? 'Edge';
  }

  return (
    <div
      className="fixed inset-y-0 right-0 z-50 w-full max-w-md flex flex-col bg-white border-l border-slate-200 shadow-xl"
      role="dialog"
      aria-modal="true"
      aria-label={`Details for ${headerTitle}`}
    >
      <div className="flex flex-col h-full overflow-hidden">
        <div className="flex items-start justify-between gap-3 px-5 py-4 border-b border-slate-200/60">
          <div className="flex items-start gap-3 min-w-0">
            <AgentAvatar name={headerAvatarName} size="md" />
            <div className="min-w-0">
              <h2 className="text-sm font-semibold text-slate-900 leading-tight truncate" title={headerTitle}>
                {headerTitle}
              </h2>
              {headerBadge && (
                <div className="mt-1">
                  <span
                    className={`inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium ${headerBadge.cls}`}
                    title="Gateway kind"
                  >
                    {headerBadge.label}
                  </span>
                </div>
              )}
              {selected.kind === 'node' && (
                <div className="mt-1 text-xs text-slate-600">
                  {NODE_TYPE_LABEL[selected.node.data.nodeType]}
                </div>
              )}
            </div>
          </div>
          <button
            ref={closeRef}
            type="button"
            onClick={onClose}
            aria-label="Close"
            className="shrink-0 inline-flex items-center justify-center h-7 w-7 rounded-md text-slate-600 hover:text-slate-700 hover:bg-slate-100 transition-colors"
          >
            <span aria-hidden="true" className="text-base leading-none">×</span>
          </button>
        </div>

        <div className="px-5 py-4 space-y-5 overflow-y-auto">
          {selected.kind === 'node' ? (
            <NodeBody node={selected.node} />
          ) : (
            <EdgeBody selection={selected} />
          )}
        </div>

        <div className="flex items-center justify-end gap-2 px-5 py-4 border-t border-slate-200/60">
          <button type="button" onClick={onClose} className={CLOSE_BTN}>
            Close
          </button>
          {selected.kind === 'node' && selected.node.data.nodeType === 'agent' && (
            <Link to={agentPath(selected.node.data.refId)} className={LINK_CTA} onClick={onClose}>
              Open detail page →
            </Link>
          )}
          {selected.kind === 'node' && selected.node.data.nodeType === 'mcp' && (
            <Link to={toolGatewayPath(selected.node.data.refId)} className={LINK_CTA} onClick={onClose}>
              Open detail page →
            </Link>
          )}
        </div>
      </div>
    </div>
  );
}

function NodeBody({ node }: { node: FlowNode }) {
  const t = node.data.nodeType;
  if (t === 'agent') return <AgentNodeBody node={node} />;
  if (t === 'mcp') return <McpNodeBody node={node} />;
  return <PrincipalNodeBody node={node} />;
}

function Row({ label, value }: { label: string; value: string }) {
  if (!value) return null;
  return (
    <div className={ROW}>
      <span className={ROW_KEY}>{label}</span>
      <span className={ROW_VAL}>{value}</span>
    </div>
  );
}


function AgentNodeBody({ node }: { node: FlowNode }) {
  const lifecycleRaw = meta(node, 'lifecycle_state');
  const badge = lifecycleRaw ? lifecycleBadge(lifecycleRaw) : null;

  return (
    <section>
      <h2 className={SECTION_TITLE}>Agent</h2>
      <div className="space-y-1.5">
        {node.data.metadata.contained === true && (
          <div className={ROW}>
            <span className={ROW_KEY}>Containment</span>
            <span className="inline-flex items-center px-2 py-0.5 rounded-full text-xs font-semibold bg-red-700 text-white">Contained</span>
          </div>
        )}
        <Row label="Tenant and account" value={nodeContext(node.data.metadata)} />
        <Row label="Origin" value={meta(node, 'origin')} />
        {badge && (
          <div className={ROW}>
            <span className={ROW_KEY}>Lifecycle</span>
            <span
              className={`inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium ${badge.cls}`}
            >
              {badge.label}
            </span>
          </div>
        )}
        <Row label="Workload identity" value={meta(node, 'identity_status') ? identityStatusLabel(meta(node, 'identity_status')) : ''} />
        <Row label="Platform" value={meta(node, 'platform') ? platformLabel(meta(node, 'platform')) : ''} />
      </div>
    </section>
  );
}

function McpNodeBody({ node }: { node: FlowNode }) {
  // The graph API calls the field `enforcement_mode`; the older name is still read.
  const enforcementRaw = meta(node, 'enforcement_mode') || meta(node, 'cedar_enforcement_mode');
  const gateway = { reader_status: meta(node, 'reader_status'), cedar_enforcement_mode: enforcementRaw, detail: null };
  // A gateway that only the organization registry detected: nothing of it was read.
  const notRead = gatewayNotRead(gateway);
  const tools = meta(node, 'tool_count');
  // A gateway of a tenant the caller does not hold, drawn because one of the caller's agents
  // subscribes to it. Its policy mode and the subscribed tools are shown, nothing else.
  const reference = referenceNote(node.data.metadata);

  return (
    <section>
      <h2 className={SECTION_TITLE}>Tool gateway</h2>
      <div className="space-y-1.5">
        <Row label="Kind" value={meta(node, 'kind')} />
        <Row label="Reader" value={notRead ? notRead.title : ''} />
        <Row label="Cedar enforcement" value={notRead || enforcementRaw ? policyCell(gateway) : ''} />
        <Row label={reference ? 'Tools your agents subscribe to' : 'Tools'} value={notRead ? NOT_READABLE : tools} />
        <Row label="Workload identity" value={meta(node, 'identity_status') ? identityStatusLabel(meta(node, 'identity_status')) : ''} />
      </div>
      {notRead && <p className="text-xs text-slate-600 mt-2">{notRead.sentence} No connection to it is drawn, because who can call it is not known.</p>}
      {reference && <p className="text-xs text-slate-600 mt-2">{reference}</p>}
    </section>
  );
}

function PrincipalNodeBody({ node }: { node: FlowNode }) {
  const kind = node.data.nodeType === 'group' ? 'group' : 'user';
  const id = node.data.refId;
  const { data: detail, loading, error } = useAsync<PrincipalDetail>(
    () => governanceGraphApi.principal(id, kind),
    [id, kind],
    'Could not load directory detail for this principal.',
  );
  return (
    <section>
      <h2 className={SECTION_TITLE}>{kind === 'group' ? 'Group' : 'User'} · directory detail</h2>
      {loading && <p className="text-sm text-slate-600">Loading directory detail…</p>}
      {error && <p className="text-sm text-rose-600">{error}</p>}
      {detail && (
        <div className="space-y-1.5">
          <Row label="Display name" value={detail.display_name} />
          <Row label="Sign-in name" value={detail.user_principal_name ?? ''} />
          <Row label="Email" value={detail.mail ?? ''} />
          <Row label="Job title" value={detail.job_title ?? ''} />
          {detail.group_names && detail.group_names.length > 0 && (
            <div className="pt-1.5">
              <p className="text-xs text-slate-600 mb-1.5">Group memberships</p>
              <div className="flex flex-wrap gap-1.5">
                {detail.group_names.map((g) => (
                  <span key={g} className={CHIP}>{g}</span>
                ))}
              </div>
            </div>
          )}
        </div>
      )}
    </section>
  );
}

function EdgeBody({ selection }: { selection: Extract<GraphSelection, { kind: 'edge' }> }) {
  const { edge, sourceLabel, targetLabel, targetMcpRefId, targetReference } = selection;
  const role = edge.data?.role ?? '';
  const edgeType = edge.data?.edgeType;
  const hasPolicy = edge.data?.hasPolicy ?? false;
  const showPolicy = edgeType === 'can_call' && hasPolicy && !!targetMcpRefId;

  return (
    <>
      <section>
        <h2 className={SECTION_TITLE}>
          {edgeType === 'can_call' ? 'Can call' : 'Has access'}
        </h2>
        <div className="space-y-1.5">
          <Row label="From" value={sourceLabel ?? ''} />
          <Row label="To" value={targetLabel ?? ''} />
          <Row label="Role" value={role} />
        </div>
      </section>
      {showPolicy &&
        (targetReference ? (
          // The policies of a gateway in another tenant are not sent: the panel says so and asks nothing.
          <section>
            <h2 className={SECTION_TITLE}>Cedar policy</h2>
            <p className="text-xs text-amber-800 bg-amber-50 border border-amber-200 rounded-lg px-3 py-2 leading-relaxed">{CEDAR_CAVEAT}</p>
            <p className="text-sm text-slate-600 mt-3">{targetReference}</p>
          </section>
        ) : (
          <CedarPanel mcpRefId={targetMcpRefId!} />
        ))}
    </>
  );
}

const CEDAR_CAVEAT = 'Cedar enforcement is on for this tool gateway.';

function CedarPanel({ mcpRefId }: { mcpRefId: string }) {
  const { data: set, loading, error } = useAsync<CedarPolicySet>(
    () => mcpServersApi.policies(mcpRefId),
    [mcpRefId],
    'Could not load Cedar policies for this tool gateway.',
  );
  const notes = policyPanelNotes(set);
  return (
    <section>
      <h2 className={SECTION_TITLE}>Cedar policy</h2>
      <p className="text-xs text-amber-800 bg-amber-50 border border-amber-200 rounded-lg px-3 py-2 leading-relaxed mb-3">
        {CEDAR_CAVEAT}
      </p>
      {loading && <p className="text-sm text-slate-600">Loading policies…</p>}
      {error && <p className="text-sm text-rose-600">{error}</p>}
      {set && (
        <div className="space-y-2.5">
          <div className={ROW}>
            <span className={ROW_KEY}>Enforcement mode</span>
            <span className={ROW_VAL}>{enforcementLabel(set.enforcement_mode)}</span>
          </div>
          {/* An empty set that comes with a note was not read, or is not shown: that is not "none". */}
          {set.policies.length === 0 ? (
            notes.length > 0 ? (
              notes.map((n) => <p key={n} className="text-sm text-slate-600">{n}</p>)
            ) : (
              <p className="text-sm text-slate-600">No policy is attached.</p>
            )
          ) : (
            <div className="overflow-hidden rounded-lg border border-slate-200">
              <table className="w-full text-left text-xs">
                <thead className="bg-slate-50 text-slate-600">
                  <tr>
                    <th scope="col" className="px-2.5 py-1.5 font-medium">Principal</th>
                    <th scope="col" className="px-2.5 py-1.5 font-medium">Tool</th>
                    <th scope="col" className="px-2.5 py-1.5 font-medium">Effect</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {set.policies.map((p) => {
                    // The same three words as the Policies tab: a policy that is not known to permit is not shown as one.
                    const effect = policyEffectChip(p.effect, p.cedar_text);
                    return (
                      <tr key={p.policy_id} className="text-slate-700">
                        <td className="px-2.5 py-1.5">{p.user_label || 'Any authorised caller'}</td>
                        <td className="px-2.5 py-1.5">{p.tool ?? 'All tools'}</td>
                        <td className="px-2.5 py-1.5">
                          <span className={`inline-flex items-center px-1.5 py-0.5 rounded-full text-[10px] font-medium ${effect.cls}`} title={effect.hint}>
                            {effect.label}
                          </span>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
