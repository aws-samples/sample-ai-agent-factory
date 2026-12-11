// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import type { MyAgentPipeline, MyAgents } from '../../api/client';

/** Wording for the "My agents" page. Pure, so every pipeline state is unit tested. */
export interface PipelineView {
  label: string;
  cls: string;
  /** Why there is nothing to show, or null when an execution is shown. */
  detail: string | null;
}

const NEUTRAL = 'bg-slate-100 text-slate-700';

/** CodePipeline execution status words. Another word is shown as recorded. */
const EXECUTION: Record<string, { label: string; cls: string }> = {
  succeeded: { label: 'Succeeded', cls: 'bg-emerald-50 text-emerald-800' },
  failed: { label: 'Failed', cls: 'bg-rose-50 text-rose-800' },
  inprogress: { label: 'In progress', cls: 'bg-blue-50 text-blue-800' },
  stopped: { label: 'Stopped', cls: 'bg-amber-50 text-amber-900' },
  stopping: { label: 'Stopping', cls: 'bg-amber-50 text-amber-900' },
  superseded: { label: 'Superseded', cls: NEUTRAL },
  cancelled: { label: 'Cancelled', cls: NEUTRAL },
};

const NO_EXECUTION: Record<string, { label: string; detail: string }> = {
  no_cell: {
    label: 'No cell configured',
    detail: 'The portal has no Workstream cell configured for this agent, so it does not know its pipeline.',
  },
  no_pipeline_configured: {
    label: 'No pipeline configured',
    detail: 'The agent’s cell names no Workload pipeline in the portal configuration.',
  },
  no_executions: { label: 'No executions yet', detail: 'The Workload pipeline has not run yet.' },
};

/** A status word for display: the known wording, else the word as recorded. */
export function executionStatus(status: string | null | undefined): { label: string; cls: string } {
  const word = (status ?? '').trim();
  if (!word) return { label: 'Not known', cls: NEUTRAL };
  return EXECUTION[word.toLowerCase()] ?? { label: word, cls: NEUTRAL };
}

/**
 * The pipeline cell of one row. A pipeline that could not be read is "Not readable" with the
 * error code, and a state this build does not know is "Not known": neither is shown as passing
 * or as having no executions.
 */
export function pipelineView(pipeline: MyAgentPipeline | null | undefined): PipelineView {
  const state = (pipeline?.state ?? '').trim().toLowerCase();
  if (state === 'ok') return { ...executionStatus(pipeline?.status), detail: null };
  if (state === 'unreadable') {
    const code = (pipeline?.error_code ?? '').trim();
    return {
      label: 'Not readable',
      cls: 'bg-amber-50 text-amber-900',
      detail: code ? `The pipeline could not be read (${code}).` : 'The pipeline could not be read.',
    };
  }
  const none = NO_EXECUTION[state];
  if (none) return { label: none.label, cls: NEUTRAL, detail: none.detail };
  return { label: 'Not known', cls: NEUTRAL, detail: 'The API gave a pipeline state this portal does not know.' };
}

function list(values: readonly string[] | null | undefined): string[] {
  return (values ?? []).filter((v) => typeof v === 'string' && v.trim() !== '');
}

export const NOTHING_TO_MATCH = 'Your sign-in carries no group and holds no tenant, so no agent can be matched to you.';

/**
 * What was looked for, as a sentence: the caller's groups, any of which may be an agent's owner
 * group, and the tenants those groups hold. It names them, or says that there are none.
 */
export function matchedByText(matched: MyAgents['matched_by'] | null | undefined): string {
  const groups = list(matched?.groups);
  const tenants = list(matched?.tenants);
  if (groups.length === 0 && tenants.length === 0) return NOTHING_TO_MATCH;
  const parts: string[] = [];
  if (groups.length > 0) parts.push(`${groups.length === 1 ? 'owner group' : 'owner groups'} ${groups.join(', ')}`);
  if (tenants.length > 0) parts.push(`${tenants.length === 1 ? 'tenant' : 'tenants'} ${tenants.join(', ')}`);
  return `Looked for ${parts.join(' and ')}.${tenants.length === 0 ? ' Your groups hold no tenant.' : ''}`;
}

/** The body of the empty state: nothing matched, and what was looked for. */
export function emptyMyAgentsText(matched: MyAgents['matched_by'] | null | undefined): string {
  const groups = list(matched?.groups);
  const tenants = list(matched?.tenants);
  if (groups.length === 0 && tenants.length === 0) return NOTHING_TO_MATCH;
  return `No agent you are shown has one of your groups as its owner group or belongs to one of your tenants. ${matchedByText(matched)}`;
}

/** Said when the API sends no note of its own. */
export const MY_AGENTS_NOTE = 'This list is a filter over the agents you are shown, not an access rule.';

/** The evaluation gate of the execution shown. No status means the gate did not run in it. */
export function evaluationGateText(status: string | null | undefined): string {
  const word = (status ?? '').trim();
  return word ? `Evaluation gate: ${executionStatus(word).label}` : 'Evaluation gate: not run in this execution';
}

/** The first seven characters of a revision, as repository hosts show it. */
export function shortRevision(revision: string | null | undefined): string | null {
  const value = (revision ?? '').trim();
  if (!value) return null;
  return /^[0-9a-f]{12,}$/i.test(value) ? value.slice(0, 7) : value;
}
