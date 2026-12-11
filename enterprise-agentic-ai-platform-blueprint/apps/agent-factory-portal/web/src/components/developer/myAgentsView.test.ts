// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { describe, expect, it } from 'vitest';
import pageSrc from './MyAgents.tsx?raw';
import { MY_AGENTS_NOTE, NOTHING_TO_MATCH, emptyMyAgentsText, evaluationGateText, executionStatus, matchedByText, pipelineView, shortRevision } from './myAgentsView';

describe('pipelineView', () => {
  it('shows the execution status of a pipeline that was read', () => {
    expect(pipelineView({ state: 'ok', status: 'Succeeded' })).toMatchObject({ label: 'Succeeded', detail: null });
    expect(pipelineView({ state: 'ok', status: 'InProgress' })).toMatchObject({ label: 'In progress', detail: null });
    expect(pipelineView({ state: 'ok', status: 'Failed' })).toMatchObject({ label: 'Failed', detail: null });
  });

  it('shows a status word it does not know as recorded, and a missing one as not known', () => {
    expect(pipelineView({ state: 'ok', status: 'Paused' }).label).toBe('Paused');
    expect(pipelineView({ state: 'ok' }).label).toBe('Not known');
  });

  it('gives the reason when there is no execution to show', () => {
    expect(pipelineView({ state: 'no_cell' })).toMatchObject({ label: 'No cell configured' });
    expect(pipelineView({ state: 'no_cell' }).detail).toContain('no Workstream cell configured');
    expect(pipelineView({ state: 'no_pipeline_configured' })).toMatchObject({ label: 'No pipeline configured' });
    expect(pipelineView({ state: 'no_executions' })).toMatchObject({ label: 'No executions yet', detail: 'The Workload pipeline has not run yet.' });
  });

  it('says "Not readable" with the error code only, never "no executions", for a pipeline that could not be read', () => {
    expect(pipelineView({ state: 'unreadable', error_code: 'AccessDeniedException' })).toMatchObject({
      label: 'Not readable',
      detail: 'The pipeline could not be read (AccessDeniedException).',
    });
    expect(pipelineView({ state: 'unreadable' }).detail).toBe('The pipeline could not be read.');
  });

  it('says "Not known" for a state it does not know or a missing pipeline', () => {
    for (const raw of [{ state: 'queued' }, { state: '' }, null, undefined]) {
      expect(pipelineView(raw).label).toBe('Not known');
    }
    // A status is not taken over from a state that is not `ok`.
    expect(pipelineView({ state: 'queued', status: 'Succeeded' }).label).toBe('Not known');
  });
});

describe('executionStatus', () => {
  it('words the evaluation gate with the same vocabulary', () => {
    expect(executionStatus('Succeeded').label).toBe('Succeeded');
    expect(executionStatus('Failed').cls).toContain('rose');
    expect(executionStatus(null).label).toBe('Not known');
  });
});

describe('what the caller was matched by', () => {
  it('names the groups and the tenants that were looked for', () => {
    expect(matchedByText({ groups: ['retail-agents'], tenants: ['retail'] })).toBe('Looked for owner group retail-agents and tenant retail.');
    expect(matchedByText({ groups: ['a', 'b'], tenants: ['retail', 'claims'] })).toBe('Looked for owner groups a, b and tenants retail, claims.');
  });

  it('says that the groups hold no tenant when they hold none', () => {
    expect(matchedByText({ groups: ['a', 'b'], tenants: [] })).toBe('Looked for owner groups a, b. Your groups hold no tenant.');
  });

  it('names what was looked for in the empty state, so an empty list explains itself', () => {
    expect(emptyMyAgentsText({ groups: ['claims-agents'], tenants: ['claims'] })).toBe(
      'No agent you are shown has one of your groups as its owner group or belongs to one of your tenants. Looked for owner group claims-agents and tenant claims.',
    );
  });

  it('says that nothing can be matched for a caller with no group and no tenant', () => {
    expect(NOTHING_TO_MATCH).toBe('Your sign-in carries no group and holds no tenant, so no agent can be matched to you.');
    expect(emptyMyAgentsText({ groups: [], tenants: [] })).toBe(NOTHING_TO_MATCH);
    expect(emptyMyAgentsText(null)).toBe(NOTHING_TO_MATCH);
    expect(matchedByText(undefined)).toBe(NOTHING_TO_MATCH);
    expect(matchedByText({ groups: [' '], tenants: [] })).toBe(NOTHING_TO_MATCH);
  });
});

describe('evaluationGateText', () => {
  it('words the gate of the execution, and says when it did not run in it', () => {
    expect(evaluationGateText('Succeeded')).toBe('Evaluation gate: Succeeded');
    expect(evaluationGateText('InProgress')).toBe('Evaluation gate: In progress');
    expect(evaluationGateText('Abandoned')).toBe('Evaluation gate: Abandoned');
    // No status is not a pass and not a failure.
    expect(evaluationGateText(null)).toBe('Evaluation gate: not run in this execution');
    expect(evaluationGateText('')).toBe('Evaluation gate: not run in this execution');
  });
});

describe('the page', () => {
  it('calls the list a filter, not an access rule, in the API’s words when it sends some', () => {
    expect(MY_AGENTS_NOTE).toBe('This list is a filter over the agents you are shown, not an access rule.');
    expect(pageSrc).toContain("{(data.note ?? '').trim() || MY_AGENTS_NOTE}");
  });

  it('says that the list is not available against an API that does not serve it', () => {
    expect(pageSrc).toContain(') : isNotFound(cause) ? (');
    expect(pageSrc.indexOf('isNotFound(cause)')).toBeLessThan(pageSrc.indexOf('error || !data'));
  });

  it('says when more agents match than are listed', () => {
    expect(pageSrc).toContain('{data.truncated && (');
  });
});

describe('shortRevision', () => {
  it('shortens a commit hash and leaves anything else as it is', () => {
    expect(shortRevision('0123456789abcdef0123456789abcdef01234567')).toBe('0123456');
    expect(shortRevision('v1.4.2')).toBe('v1.4.2');
    expect(shortRevision('')).toBeNull();
    expect(shortRevision(null)).toBeNull();
  });
});
