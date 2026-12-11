// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { fleetApi, isRouteNotServed, type FleetDashboard, type FleetDashboardSections } from '../api/client';

export class OversizedFleetSection extends Error {}

export function fleetRetry(cause: unknown, reload: () => void) {
  return cause instanceof OversizedFleetSection ? undefined : reload;
}

/** Each visit to Fleet shares one inventory read among the cards. The result stays within that page. */
export function createFleetDashboardReader() {
  let dashboard: Promise<FleetDashboard> | undefined;
  let inFlight = false;
  let legacy = false;

  return async function read<Section extends keyof FleetDashboardSections>(
    section: Section,
    standalone: () => Promise<NonNullable<FleetDashboard[Section]>>,
    isRetry: boolean,
  ): Promise<NonNullable<FleetDashboard[Section]>> {
    if (legacy) return standalone();
    let result: FleetDashboard;
    try {
      if (!dashboard || (isRetry && !inFlight)) {
        inFlight = true;
        dashboard = fleetApi.dashboard().finally(() => { inFlight = false; });
      }
      result = await dashboard;
    } catch (error) {
      if (isRouteNotServed(error)) {
        legacy = true;
        return standalone();
      }
      throw error;
    }
    const value = result[section];
    if (result.oversized_sections?.includes(section)) {
      throw new OversizedFleetSection(result.errors?.[section] || 'This section exceeds the Fleet dashboard response size limit.');
    }
    if (result.errors?.[section] || value == null) {
      throw new Error(result.errors?.[section] || `The fleet dashboard did not return ${section}.`);
    }
    return value;
  };
}
