// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { afterEach, describe, expect, it, vi } from 'vitest';
import client, { ApiRequestError, fleetApi, type FleetDashboard } from '../api/client';
import { createFleetDashboardReader, fleetRetry, OversizedFleetSection } from './fleetDashboard';
import fleetSource from './Fleet.tsx?raw';
import directorySource from './FleetAgentDirectory.tsx?raw';
import inventorySource from './governance/AgentsList.tsx?raw';

const snapshot: FleetDashboard = {
  summary: { agents_total: 0 },
  agents: [],
  health: { checked_at: '', cells: [], totals: { healthy: 0, needs_attention: 0, critical: 0, no_data: 0 } },
  posture: { accounts: [] },
  observed: { services: [], window_hours: 24 },
  errors: {},
};
const sections = ['summary', 'agents', 'health', 'posture', 'observed'] as const;

afterEach(() => vi.restoreAllMocks());

describe('Fleet dashboard reads', () => {
  it('retains healthy sections and offers the searchable directory instead of retrying oversized agent rows', async () => {
    const get = vi.spyOn(client, 'get').mockResolvedValue({ data: {
      ...snapshot, agents: null, oversized_sections: ['agents'], errors: { agents: 'Size limit' },
    } });
    const read = createFleetDashboardReader();
    const standalone = vi.fn();
    const cause = await read('agents', standalone, false).catch((error: unknown) => error);
    expect(cause).toBeInstanceOf(OversizedFleetSection);
    expect(fleetRetry(cause, standalone)).toBeUndefined();
    expect(fleetRetry(new Error('Temporarily unavailable'), standalone)).toBe(standalone);
    expect(await read('health', standalone, false)).toEqual(snapshot.health);
    expect(get).toHaveBeenCalledTimes(1);
    expect(standalone).not.toHaveBeenCalled();
    expect(fleetSource).toContain('<FleetAgentDirectory fromFleet />');
    expect(inventorySource).toContain('cause.status === 413');
    expect(inventorySource).toContain('filters={filters} mine={narrowed}');
    expect(directorySource).toContain('to={agentPath(agent.id)}');
    get.mockResolvedValue({ data: { items: [{ id: 'last-agent', name: 'Last agent' }], next_after: null } });
    const last = await fleetApi.agentsPage('last', 'previous-id');
    expect(last.items[0].id).toBe('last-agent');
    expect(get).toHaveBeenLastCalledWith('/fleet/agents-page', { params: { q: 'last', after: 'previous-id' } });
  });
  it('makes one authenticated API client call for all five concurrent sections, including an overlapping read', async () => {
    const get = vi.spyOn(client, 'get').mockResolvedValue({ data: snapshot });
    const standalone = vi.fn(async () => { throw new Error('unexpected standalone read'); });
    const read = createFleetDashboardReader();
    const reads = [...sections, 'summary'] as const;
    const results = await Promise.all(reads.map((section) => read(section, standalone, false)));
    expect(results).toEqual(reads.map((section) => snapshot[section]));
    expect(get.mock.calls).toEqual([['/fleet/dashboard']]);
    expect(standalone).not.toHaveBeenCalled();
  });

  it('reads fresh data on a new visit, keeping each snapshot in its own page', async () => {
    vi.spyOn(client, 'get').mockResolvedValueOnce({ data: snapshot })
      .mockResolvedValueOnce({ data: { ...snapshot, summary: { agents_total: 3 } } });
    const standalone = vi.fn();
    const first = createFleetDashboardReader();
    const second = createFleetDashboardReader();
    expect(await first('summary', standalone, false)).toEqual({ agents_total: 0 });
    expect(await second('summary', standalone, false)).toEqual({ agents_total: 3 });
  });

  it('keeps a failed panel separate and coalesces simultaneous retries into a fresh bounded dashboard read', async () => {
    const get = vi.spyOn(client, 'get').mockResolvedValueOnce({ data: {
      ...snapshot, health: null, errors: { health: 'Unable to read health.' },
    } }).mockResolvedValue({ data: snapshot });
    const read = createFleetDashboardReader();
    const standalone = vi.fn();
    await expect(read('health', standalone, false)).rejects.toThrow('Unable to read health.');
    await expect(read('summary', vi.fn(), false)).resolves.toEqual(snapshot.summary);
    expect(get).toHaveBeenCalledTimes(1);
    await expect(Promise.all([read('health', standalone, true), read('observed', standalone, true)]))
      .resolves.toEqual([snapshot.health, snapshot.observed]);
    await expect(read('health', standalone, true)).resolves.toEqual(snapshot.health);
    expect(get.mock.calls).toEqual([['/fleet/dashboard'], ['/fleet/dashboard'], ['/fleet/dashboard']]);
    expect(standalone).not.toHaveBeenCalled();
  });

  it('shows missing section data as a read failure', async () => {
    vi.spyOn(client, 'get').mockResolvedValue({ data: { ...snapshot, agents: null } });
    const standalone = vi.fn();
    await expect(createFleetDashboardReader()('agents', standalone, false)).rejects.toThrow('did not return agents');
    expect(standalone).not.toHaveBeenCalled();
  });

  it('reads only the chosen telemetry window on a change, including a return to the initial window', async () => {
    expect(fleetSource).toContain("selectedHours === null\n      ? read('observed', () => omniApi.observedServices(hours), retry)\n      : omniApi.observedServices(hours)");
  });

  it('uses the existing section routes when the API does not serve the dashboard', async () => {
    const get = vi.spyOn(client, 'get').mockRejectedValue(new ApiRequestError('Not Found', 404, 'Not Found'));
    const read = createFleetDashboardReader();
    const summary = vi.fn(async () => ({ agents_total: 4 }));
    const noPosture = new ApiRequestError('Not Found', 404, 'Not Found');
    const posture = vi.fn(async () => { throw noPosture; });
    await expect(read('summary', summary, false)).resolves.toEqual({ agents_total: 4 });
    await expect(read('posture', posture, false)).rejects.toBe(noPosture);
    await expect(read('summary', summary, true)).resolves.toEqual({ agents_total: 4 });
    expect(summary).toHaveBeenCalledTimes(2);
    expect(posture).toHaveBeenCalledTimes(1);
    expect(get).toHaveBeenCalledTimes(1);
  });

  it.each([403, 404, 502])('propagates a service or scope failure (%i) without fanning out requests', async (status) => {
    const failure = new ApiRequestError('Read failed.', status, 'Read failed.');
    const get = vi.spyOn(client, 'get').mockRejectedValue(failure);
    const read = createFleetDashboardReader();
    const standalone = vi.fn();
    for (const section of sections) {
      await expect(read(section, standalone, false)).rejects.toBe(failure);
    }
    await expect(read('agents', standalone, true)).rejects.toBe(failure);
    expect(standalone).not.toHaveBeenCalled();
    expect(get.mock.calls).toEqual([['/fleet/dashboard'], ['/fleet/dashboard']]);
  });
});
