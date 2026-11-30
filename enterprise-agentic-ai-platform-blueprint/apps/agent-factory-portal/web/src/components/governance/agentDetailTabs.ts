// SPDX-License-Identifier: Apache-2.0
// Derived from Agentic Governance Platform (Apache-2.0); modified for the Agent Factory Portal.
import type { Origin } from '../../api/client';

/** Tabs of the agent detail page. One list, so the page and its test cannot drift. */
export interface AgentTab {
  id: string;
  label: string;
  /** Shown only for agents the factory deployed, not for records registered by hand. */
  deployedOnly?: boolean;
  /** Part of the governed actions feature. */
  governedOnly?: boolean;
}

export const ALL_TABS: AgentTab[] = [
  { id: 'overview', label: 'Overview' },
  { id: 'tool-subscriptions', label: 'Tool subscriptions' },
  { id: 'deployment', label: 'Deployment', deployedOnly: true },
  { id: 'traces', label: 'Traces' },
  { id: 'cost', label: 'Cost' },
  { id: 'evaluations', label: 'Release evidence' },
  { id: 'posture', label: 'Security posture' },
  { id: 'data-access', label: 'Data access' },
  { id: 'containment', label: 'Containment', governedOnly: true },
];

/**
 * The tabs to show. Containment exists only when governed actions are switched on; with them
 * off it is not listed and its address resolves to the first tab.
 */
export function visibleTabs(origin: Origin, opts: { governedActions?: boolean } = {}): AgentTab[] {
  return ALL_TABS.filter(
    (t) => (!t.deployedOnly || origin === 'Deployed') && (!t.governedOnly || opts.governedActions === true),
  );
}

/** The tab to show for a requested id, falling back to the first visible one. */
export function resolveTab(tabs: AgentTab[], requested: string | null | undefined): AgentTab {
  return tabs.find((t) => t.id === requested) ?? tabs[0];
}

/**
 * Whether the selected tab's button takes the keyboard focus after the shown tab changed.
 *
 * A link inside a tab that leads to another tab ("See Security posture" on the Overview) is
 * removed from the page together with its tab. The focus it held is then nowhere, and the next
 * Tab key would start again at the top of the page with nothing announced. So when the shown
 * tab changes and nothing holds the focus, the selected tab takes it, which is where the focus
 * is after pressing a tab of the bar itself.
 *
 * `previousTab` is the tab shown before, or null when the page has only now drawn one: a page
 * that loads never moves the focus. `focusHeld` is true while an element of the page holds the
 * focus (a pressed tab button keeps it), and the focus is then left where it is.
 */
export function movesFocusToSelectedTab(previousTab: string | null, shownTab: string | null, focusHeld: boolean): boolean {
  return previousTab !== null && shownTab !== null && previousTab !== shownTab && !focusHeld;
}
