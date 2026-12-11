// SPDX-License-Identifier: Apache-2.0
// Derived from Agentic Governance Platform (Apache-2.0); modified for the Agent Factory Portal.
import type { McpServerKind } from '../../api/client';

/** Tabs of the tool gateway detail page. */
export interface McpServerTab {
  id: string;
  label: string;
  /** Shown only for gateway-kind records, which are the ones that carry a policy engine. */
  gatewayOnly?: boolean;
  /** Not shown for a reference: its policies and its callers are not sent. */
  ownOnly?: boolean;
}

export const ALL_MCP_TABS: McpServerTab[] = [
  { id: 'overview', label: 'Overview' },
  { id: 'tools', label: 'Tools' },
  { id: 'policies', label: 'Policies', gatewayOnly: true, ownOnly: true },
  { id: 'connected-agents', label: 'Connected agents', ownOnly: true },
];

/**
 * The tabs of one gateway. A reference (a gateway of a tenant the caller does not hold) keeps
 * Overview and Tools only, so no policy or caller is ever asked of the API for it.
 */
export function visibleMcpTabs(kind: McpServerKind, { reference = false }: { reference?: boolean } = {}): McpServerTab[] {
  return ALL_MCP_TABS.filter((t) => (!t.gatewayOnly || kind === 'gateway') && !(reference && t.ownOnly));
}

/** The address callers use: the record's own endpoint, else the gateway URL. */
export function mcpEndpoint(
  mcp: { endpoint_url?: string | null; gateway_url?: string | null },
): { url: string; fromGateway: boolean } | null {
  if (mcp.endpoint_url) return { url: mcp.endpoint_url, fromGateway: false };
  if (mcp.gateway_url) return { url: mcp.gateway_url, fromGateway: true };
  return null;
}
