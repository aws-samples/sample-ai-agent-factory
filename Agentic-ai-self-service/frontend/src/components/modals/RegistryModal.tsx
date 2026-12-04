/**
 * RegistryModal — Phase 2 Gap 2A agent registry with two-persona approval workflow.
 *
 * ADMIN (registry-admin or org-admin group): see all entries, pending review tab,
 * approve/reject submissions.
 * DEVELOPER (others): see approved entries + own pending entries, no approve/reject UI.
 */

import { useCallback, useEffect, useId, useRef, useState } from 'react';
import {
  searchRegistryApi,
  cloneFromRegistryApi,
  approveRegistryApi,
  rejectRegistryApi,
  getErrorMessage,
  type RegistryEntry,
  type RegistryCanvasSnapshot,
} from '../../services/api';
import { useIsRegistryAdmin } from '../../auth/useIsRegistryAdmin';
import { AwsRegistryPanel } from './AwsRegistryPanel';
import { LiteLLMRegistryPanel } from './LiteLLMRegistryPanel';
import { DeployTargetsPanel } from './DeployTargetsPanel';
import { WorkspacesPanel } from './WorkspacesPanel';
import { RegistryEntryDetail } from './registry/RegistryEntryDetail';
import { McpServersPanel } from './registry/McpServersPanel';
import { TokenInfoCard } from './registry/TokenInfoCard';
import { ModalShell } from './ModalShell';
import { useDialogFocusTrap } from '../../hooks/useDialogFocusTrap';

// ============================================================================
// Props
// ============================================================================

export interface RegistryModalProps {
  isOpen: boolean;
  onClose: () => void;
  onClone?: (snapshot: RegistryCanvasSnapshot) => void;
}

const REGISTRY_VIEWS = [
  ['agents', 'Agent blueprints'],
  ['mcp', 'MCP servers'],
  ['identity', 'My identity'],
] as const;
type RegistryView = (typeof REGISTRY_VIEWS)[number][0];

// ============================================================================
// Component
// ============================================================================

export function RegistryModal({ isOpen, onClose, onClone }: RegistryModalProps) {
  const isAdmin = useIsRegistryAdmin();
  const [scope, setScope] = useState<'all' | 'mine' | 'public' | 'pending'>('all');
  const [query, setQuery] = useState('');
  const [entries, setEntries] = useState<RegistryEntry[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [cloning, setCloning] = useState<string | null>(null);
  const [approving, setApproving] = useState<string | null>(null);
  const [rejecting, setRejecting] = useState<string | null>(null);
  const [rejectReason, setRejectReason] = useState('');
  // Master-detail: the selected entry opens the 4-tab detail view; null = list.
  const [selected, setSelected] = useState<RegistryEntry | null>(null);
  // Status filter tabs (with live counts), ported from the reference registry.
  const [statusFilter, setStatusFilter] = useState<'all' | 'approved' | 'pending' | 'rejected'>('all');
  // Top-level view: agent blueprints, external MCP-server catalog, or the
  // signed-in user's identity/scopes (Loom-study 1.3).
  const [view, setView] = useState<RegistryView>('agents');
  const [rejectCandidate, setRejectCandidate] = useState<RegistryEntry | null>(null);
  const dialogRef = useRef<HTMLDivElement>(null);
  const titleId = useId();
  const rejectReasonId = useId();

  const closeRegistry = useCallback(() => {
    setRejectCandidate(null);
    setRejectReason('');
    onClose();
  }, [onClose]);
  useDialogFocusTrap(isOpen, dialogRef, undefined, closeRegistry);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const results = await searchRegistryApi({ q: query || undefined, scope });
      setEntries(results);
    } catch (e) {
      setError(getErrorMessage(e));
    } finally {
      setLoading(false);
    }
  }, [query, scope]);

  useEffect(() => {
    if (isOpen) {
      void load();
    } else {
      // Reset master-detail + filter when the modal closes so it reopens on the list.
      setSelected(null);
      setStatusFilter('all');
      setView('agents');
    }
  }, [isOpen, load]);

  // Live status counts across the currently-loaded (scope-filtered) entries.
  const statusCounts = entries.reduce(
    (acc, e) => {
      const s = (e.status || 'approved') as 'approved' | 'pending' | 'rejected';
      acc[s] = (acc[s] || 0) + 1;
      return acc;
    },
    {} as Record<string, number>,
  );

  const visibleEntries = entries.filter(
    (e) => statusFilter === 'all' || (e.status || 'approved') === statusFilter,
  );

  const handleClone = async (entry: RegistryEntry) => {
    if (!onClone) return;
    // Only allow cloning approved entries (or own entries for the owner)
    const status = entry.status || 'approved';
    if (status !== 'approved' && !entry.is_owner) {
      setError('Only approved agents can be cloned');
      return;
    }
    setCloning(entry.agent_slug);
    setError(null);
    try {
      const result = await cloneFromRegistryApi(entry.agent_slug);
      onClone(result.canvas_snapshot);
      onClose();
    } catch (e) {
      setError(getErrorMessage(e));
    } finally {
      setCloning(null);
    }
  };

  const handleApprove = async (slug: string, reviewedDigest?: string) => {
    setApproving(slug);
    setError(null);
    try {
      if (!reviewedDigest) throw new Error('Refresh and review this submission before approving it.');
      await approveRegistryApi(slug, reviewedDigest);
      await load(); // refresh list
    } catch (e) {
      setError(getErrorMessage(e));
    } finally {
      setApproving(null);
    }
  };

  const handleReject = async (slug: string) => {
    setRejecting(slug);
    setRejectCandidate(null);
    setError(null);
    try {
      await rejectRegistryApi(slug, rejectReason.trim() || undefined);
      setRejectReason('');
      await load();
    } catch (e) {
      setError(getErrorMessage(e));
    } finally {
      setRejecting(null);
    }
  };

  const handleViewTabKeyDown = useCallback(
    (event: React.KeyboardEvent<HTMLButtonElement>, currentView: RegistryView) => {
      if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;

      const currentIndex = Math.max(
        0,
        REGISTRY_VIEWS.findIndex(([key]) => key === currentView),
      );
      let nextIndex = currentIndex;
      if (event.key === 'Home') nextIndex = 0;
      if (event.key === 'End') nextIndex = REGISTRY_VIEWS.length - 1;
      if (event.key === 'ArrowRight') {
        nextIndex = (currentIndex + 1) % REGISTRY_VIEWS.length;
      }
      if (event.key === 'ArrowLeft') {
        nextIndex = (currentIndex - 1 + REGISTRY_VIEWS.length) % REGISTRY_VIEWS.length;
      }

      event.preventDefault();
      const nextView = REGISTRY_VIEWS[nextIndex][0];
      setView(nextView);
      setSelected(null);
      document.getElementById(`registry-view-tab-${nextView}`)?.focus();
    },
    [],
  );

  const handleSearch = (e: React.FormEvent) => {
    e.preventDefault();
    void load();
  };

  if (!isOpen) return null;

  return (
    <>
    <div className="fixed inset-0 z-50 flex items-center justify-center">
      {/* Overlay */}
      <div
        className="absolute inset-0 bg-black/40"
        onClick={closeRegistry}
        aria-hidden="true"
      />

      {/* Panel */}
      <div
        ref={dialogRef}
        className="relative rounded-xl w-full max-w-4xl max-h-[85vh] flex flex-col"
        style={{ background: 'var(--color-surface-elevated)', boxShadow: 'var(--elevation-4)', border: '1px solid var(--color-border)' }}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
      >
        {/* Header */}
        <div className="flex items-center justify-between px-6 py-4 border-b" style={{ borderColor: 'var(--color-border)', background: 'var(--color-bg-subtle)' }}>
          <div>
            <h2 id={titleId} className="text-lg font-semibold tracking-tight" style={{ color: 'var(--color-text-primary)' }}>
              Agent Registry {isAdmin && <span className="text-xs font-normal" style={{ color: 'var(--accent)' }}>(Admin)</span>}
            </h2>
            <p className="text-xs mt-0.5" style={{ color: 'var(--color-text-secondary)' }}>
              {isAdmin
                ? 'Browse, approve, and manage published agent blueprints'
                : 'Browse and clone published agent blueprints to your canvas'}
            </p>
          </div>
          <button
            type="button"
            onClick={closeRegistry}
            className="text-gray-400 hover:text-gray-600 transition-colors"
            aria-label="Close"
          >
            <svg
              className="w-5 h-5"
              fill="none"
              stroke="currentColor"
              strokeWidth={2}
              viewBox="0 0 24 24"
            >
              <path d="M6 18L18 6M6 6l12 12" strokeLinecap="round" />
            </svg>
          </button>
        </div>

        {/* Top-level view toggle: agent blueprints vs external MCP-server catalog. */}
        <div
          className="flex gap-1 px-6 pt-3 border-b"
          style={{ borderColor: 'var(--color-border)' }}
          role="tablist"
          aria-label="Registry views"
        >
          {REGISTRY_VIEWS.map(([key, label]) => (
            <button
              key={key}
              id={`registry-view-tab-${key}`}
              type="button"
              role="tab"
              aria-selected={view === key}
              aria-controls="registry-view-panel"
              tabIndex={view === key ? 0 : -1}
              onClick={() => { setView(key); setSelected(null); }}
              onKeyDown={(event) => handleViewTabKeyDown(event, key)}
              className="px-3.5 py-2 text-sm border-b-2 -mb-px transition-colors"
              style={{
                color: view === key ? 'var(--color-text-primary)' : 'var(--color-text-secondary)',
                borderBottomColor: view === key ? 'var(--accent)' : 'transparent',
              }}
            >
              {label}
            </button>
          ))}
        </div>

        <div
          className="flex-1 min-h-0 flex flex-col"
          role="tabpanel"
          id="registry-view-panel"
          aria-labelledby={`registry-view-tab-${view}`}
          tabIndex={0}
        >
        {/* Error banner — shown in both list and detail modes. */}
        {error && (
          <div className="mx-6 mt-4 px-3 py-2 rounded-lg border border-red-200 bg-red-50 text-xs text-red-700" role="alert">
            {error}
          </div>
        )}

        {view === 'identity' ? (
          <div className="flex-1 overflow-y-auto px-6 py-4">
            <TokenInfoCard />
          </div>
        ) : view === 'mcp' ? (
          <div className="flex-1 overflow-y-auto px-6 py-4">
            <McpServersPanel />
          </div>
        ) : /* Detail view (master-detail): render the 4-tab detail for a selected
            entry; otherwise fall through to the browse list below. */
        selected ? (
          <RegistryEntryDetail
            entry={selected}
            isAdmin={isAdmin}
            cloning={cloning === selected.agent_slug}
            onBack={() => setSelected(null)}
            onClone={(e) => void handleClone(e)}
          />
        ) : (
        <>
        {/* Search bar */}
        <div className="px-6 py-4 border-b border-gray-200 bg-gray-50">
          <form onSubmit={handleSearch} className="flex gap-2">
            <input
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search by name or description..."
              aria-label="Search registry agents"
              className="flex-1 px-3 py-2 text-sm border border-gray-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500 focus:border-transparent"
            />
            <select
              value={scope}
              onChange={(e) => setScope(e.target.value as typeof scope)}
              aria-label="Registry visibility scope"
              className="px-3 py-2 text-sm border border-gray-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500 focus:border-transparent bg-white"
            >
              <option value="all">All visible</option>
              <option value="mine">My agents</option>
              <option value="public">Public</option>
              {isAdmin && <option value="pending">Pending review</option>}
            </select>
            <button
              type="submit"
              disabled={loading}
              className="px-4 py-2 text-sm font-medium bg-blue-600 text-white rounded-lg hover:bg-blue-700 disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
            >
              {loading ? 'Searching...' : 'Search'}
            </button>
          </form>
          {/* Phase 6 (Loom) — AWS Agent Registry federation (opt-in). */}
          <div className="mt-3">
            <AwsRegistryPanel />
          </div>
          {/* Workstream B — LiteLLM as an alternative registry backend (opt-in).
              A sibling of the AWS panel above, not a replacement for it: the
              built-in catalog stays the default until an admin activates this. */}
          <div className="mt-3">
            <LiteLLMRegistryPanel />
          </div>
          {/* Phase 7 — multi-region / multi-account deployment targets (opt-in). */}
          <div className="mt-3">
            <DeployTargetsPanel />
          </div>
          {/* Plan §3.B — workspaces, policy and risk-tiered admission (flag `workspacePolicy`, admins). */}
          <div className="mt-3">
            <WorkspacesPanel isAdmin={isAdmin} />
          </div>
          {/* Status filter tabs with live counts (reference-registry pattern). */}
          <div className="flex gap-2 mt-3 flex-wrap" role="group" aria-label="Filter agents by status">
            {([
              ['all', `All (${entries.length})`],
              ['approved', `Approved (${statusCounts.approved || 0})`],
              ['pending', `Pending (${statusCounts.pending || 0})`],
              ['rejected', `Rejected (${statusCounts.rejected || 0})`],
            ] as const).map(([key, label]) => (
              <button
                key={key}
                type="button"
                onClick={() => setStatusFilter(key)}
                aria-pressed={statusFilter === key}
                className={`px-3 py-1 rounded-full text-xs border transition-colors ${
                  statusFilter === key
                    ? 'bg-blue-600 text-white border-blue-600'
                    : 'bg-white text-gray-600 border-gray-300 hover:border-gray-400'
                }`}
              >
                {label}
              </button>
            ))}
          </div>
        </div>

        {/* Content area */}
        <div className="flex-1 overflow-y-auto px-6 py-4" tabIndex={0}>
          {loading && entries.length === 0 ? (
            <div className="text-sm text-gray-500">Loading agents...</div>
          ) : visibleEntries.length === 0 ? (
            <div className="text-center py-16">
              <div className="w-16 h-16 mx-auto mb-4 rounded-2xl bg-gray-100 flex items-center justify-center">
                <svg className="w-8 h-8 text-gray-400" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                  <path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20" /><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z" />
                </svg>
              </div>
              <div className="text-sm font-semibold text-gray-700 mb-1">
                No agents found
              </div>
              <div className="text-xs text-gray-500">
                {query
                  ? 'Try a different search term or scope'
                  : scope === 'pending'
                  ? 'No pending submissions'
                  : 'No published agents match your scope. Publish your first agent after deploying!'}
              </div>
            </div>
          ) : (
            <div className="grid grid-cols-1 gap-3">
              {visibleEntries.map((entry) => {
                const status = entry.status || 'approved';
                // A row projected from an external catalog has no canvas snapshot to
                // clone — there is no blueprint behind it, only an MCP server record —
                // so the backend answers 501. Disable the button rather than let it
                // fail, and say why in the tooltip. `read_only` is the backend's own
                // verdict (from the active provider's capabilities), not inferred here.
                const readOnly = entry.read_only === true;
                const canClone = (status === 'approved' || entry.is_owner) && !readOnly;
                const showApprovalActions = isAdmin && status === 'pending';

                return (
                  <div
                    key={entry.agent_slug}
                    className="border border-gray-200 rounded-lg p-4 bg-white hover:border-blue-300 transition-colors"
                  >
                    <div className="flex items-start justify-between gap-3">
                      <div className="flex-1 min-w-0">
                        <div className="flex items-center gap-2 mb-1">
                          <h3 className="text-sm font-semibold text-gray-900 tracking-tight">
                            {entry.display_name}
                          </h3>
                          {/* Status badge */}
                          <span
                            className={`inline-flex items-center px-1.5 py-0.5 rounded text-[10px] font-medium uppercase tracking-wide ${
                              status === 'pending'
                                ? 'bg-amber-100 text-amber-700'
                                : status === 'approved'
                                ? 'bg-emerald-100 text-emerald-700'
                                : 'bg-red-100 text-red-700'
                            }`}
                          >
                            {status}
                          </span>
                          {/* Visibility badge */}
                          <span
                            className={`inline-flex items-center px-1.5 py-0.5 rounded text-[10px] font-medium uppercase tracking-wide ${
                              entry.visibility === 'public'
                                ? 'bg-green-100 text-green-700'
                                : entry.visibility === 'org'
                                ? 'bg-blue-100 text-blue-700'
                                : 'bg-gray-100 text-gray-600'
                            }`}
                          >
                            {entry.visibility}
                          </span>
                          {entry.is_owner && (
                            <span className="inline-flex items-center px-1.5 py-0.5 rounded bg-amber-100 text-amber-700 text-[10px] font-medium uppercase tracking-wide">
                              owner
                            </span>
                          )}
                          {/* Provenance. With a pluggable backend the grid can no
                              longer assume every row is a platform-published
                              blueprint, and the difference is not cosmetic: a
                              projected row is governed elsewhere and cannot be
                              edited, reviewed or cloned here. */}
                          {entry.source && entry.source !== 'platform' && (
                            <span
                              className="inline-flex items-center px-1.5 py-0.5 rounded bg-violet-100 text-violet-700 text-[10px] font-medium uppercase tracking-wide"
                              title={`Projected from the ${entry.source} catalog`}
                            >
                              {entry.source}
                            </span>
                          )}
                          {readOnly && (
                            <span className="inline-flex items-center px-1.5 py-0.5 rounded bg-gray-100 text-gray-600 text-[10px] font-medium uppercase tracking-wide">
                              read-only
                            </span>
                          )}
                        </div>
                        <p className="text-xs text-gray-600 mb-2 line-clamp-2">
                          {entry.description || 'No description provided.'}
                        </p>
                        {entry.tags.length > 0 && (
                          <div className="flex flex-wrap gap-1 mb-2">
                            {entry.tags.map((tag) => (
                              <span
                                key={tag}
                                className="inline-flex items-center px-1.5 py-0.5 rounded bg-gray-100 text-gray-700 text-[10px]"
                              >
                                {tag}
                              </span>
                            ))}
                          </div>
                        )}
                        {entry.rejection_reason && (
                          <div className="text-xs text-red-600 mb-2 italic">
                            Rejected: {entry.rejection_reason}
                          </div>
                        )}
                        <div className="flex items-center gap-3 text-[10px] text-gray-500">
                          <span style={{ fontVariantNumeric: 'tabular-nums' }}>
                            {entry.usage_count} clone{entry.usage_count !== 1 ? 's' : ''}
                          </span>
                          {entry.source_runtime_name && (
                            <span className="font-mono text-[9px]">
                              {entry.source_runtime_name}
                            </span>
                          )}
                          <span>
                            {new Date(entry.updated_at).toLocaleDateString()}
                          </span>
                        </div>
                      </div>
                      <div className="flex flex-col gap-2">
                        <button
                          type="button"
                          onClick={() => setSelected(entry)}
                          className="px-3 py-1.5 text-xs font-semibold border border-gray-300 text-gray-700 rounded-lg hover:border-blue-400 hover:text-blue-700 transition-colors whitespace-nowrap"
                          aria-label={`View details for ${entry.display_name}`}
                        >
                          View details
                        </button>
                        {/* Clone button */}
                        <button
                          type="button"
                          onClick={() => void handleClone(entry)}
                          disabled={cloning !== null || !onClone || !canClone}
                          className="px-3 py-1.5 text-xs font-semibold bg-blue-600 text-white rounded-lg hover:bg-blue-700 disabled:opacity-40 disabled:cursor-not-allowed transition-all duration-150 whitespace-nowrap flex items-center gap-1.5"
                          title={
                            readOnly
                              ? 'Projected from an external catalog — it is an MCP server record, not a canvas blueprint, so there is nothing to clone'
                              : canClone
                              ? 'Clone this agent to your canvas'
                              : 'Only approved agents can be cloned'
                          }
                          aria-label={`Clone ${entry.display_name} to canvas`}
                        >
                          {cloning === entry.agent_slug ? (
                            <>
                              <svg className="w-3 h-3 animate-spin" viewBox="0 0 24 24" fill="none" aria-hidden="true">
                                <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" />
                                <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z" />
                              </svg>
                              Cloning...
                            </>
                          ) : (
                            <>
                              <svg className="w-3 h-3" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                                <path d="M12 5v14M5 12h14" />
                              </svg>
                              Clone
                            </>
                          )}
                        </button>
                        {/* Admin approve/reject buttons */}
                        {showApprovalActions && (
                          <>
                            <button
                              type="button"
                              onClick={() => void handleApprove(entry.agent_slug, entry.content_digest)}
                              disabled={approving !== null}
                              className="px-3 py-1.5 text-xs font-semibold bg-emerald-600 text-white rounded-lg hover:bg-emerald-700 disabled:opacity-40 disabled:cursor-not-allowed transition-all duration-150 whitespace-nowrap"
                              title="Approve this submission"
                              aria-label={`Approve ${entry.display_name}`}
                            >
                              {approving === entry.agent_slug ? 'Approving...' : 'Approve'}
                            </button>
                            <button
                              type="button"
                              onClick={() => {
                                setRejectReason('');
                                setRejectCandidate(entry);
                              }}
                              disabled={rejecting !== null}
                              className="px-3 py-1.5 text-xs font-semibold bg-red-600 text-white rounded-lg hover:bg-red-700 disabled:opacity-40 disabled:cursor-not-allowed transition-all duration-150 whitespace-nowrap"
                              title="Reject this submission"
                              aria-label={`Reject ${entry.display_name}`}
                            >
                              {rejecting === entry.agent_slug ? 'Rejecting...' : 'Reject'}
                            </button>
                          </>
                        )}
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
        </>
        )}
        </div>
      </div>
    </div>
      <ModalShell
        isOpen={rejectCandidate !== null}
        onClose={() => {
          setRejectCandidate(null);
          setRejectReason('');
        }}
        title={rejectCandidate ? `Reject ${rejectCandidate.display_name}?` : 'Reject agent?'}
        width="min(480px, calc(100vw - 2rem))"
        data-testid="registry-reject-dialog"
        footer={
          <>
            <button
              type="button"
              onClick={() => {
                setRejectCandidate(null);
                setRejectReason('');
              }}
              className="px-4 py-2 text-sm font-medium border rounded-md"
            >
              Cancel
            </button>
            <button
              type="button"
              onClick={() => {
                if (rejectCandidate) void handleReject(rejectCandidate.agent_slug);
              }}
              disabled={!rejectCandidate || rejecting !== null}
              className="px-4 py-2 text-sm font-medium text-white bg-red-600 rounded-md hover:bg-red-700 disabled:opacity-40"
            >
              {rejecting ? 'Rejecting…' : 'Reject agent'}
            </button>
          </>
        }
      >
        <div className="p-5">
          <label htmlFor={rejectReasonId} className="block text-sm font-medium mb-2">
            Rejection reason <span className="font-normal text-gray-500">(optional)</span>
          </label>
          <textarea
            id={rejectReasonId}
            data-autofocus="true"
            value={rejectReason}
            onChange={(event) => setRejectReason(event.target.value)}
            rows={4}
            className="w-full px-3 py-2 text-sm border border-gray-300 rounded-md"
          />
        </div>
      </ModalShell>
    </>
  );
}
