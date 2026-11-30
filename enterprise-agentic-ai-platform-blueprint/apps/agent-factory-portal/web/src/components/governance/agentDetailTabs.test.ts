// SPDX-License-Identifier: Apache-2.0
// Derived from Agentic Governance Platform (Apache-2.0); modified for the Agent Factory Portal.
import { describe, expect, it } from 'vitest';
import pageSrc from './AgentDetail.tsx?raw';
import uiSrc from '../shared/ui.tsx?raw';
import { ALL_TABS, movesFocusToSelectedTab, resolveTab, visibleTabs } from './agentDetailTabs';

describe('agent detail tabs', () => {
  it('lists the read-only tabs in order when governed actions are off', () => {
    expect(visibleTabs('Deployed').map((t) => t.id)).toEqual([
      'overview', 'tool-subscriptions', 'deployment', 'traces', 'cost', 'evaluations', 'posture', 'data-access',
    ]);
    expect(visibleTabs('Deployed', { governedActions: false }).map((t) => t.id)).not.toContain('containment');
    expect(ALL_TABS.find((t) => t.id === 'evaluations')?.label).toBe('Release evidence');
  });

  it('lists Security posture and Data access for every agent, after the release evidence', () => {
    const labels = Object.fromEntries(ALL_TABS.map((t) => [t.id, t.label]));
    expect(labels.posture).toBe('Security posture');
    expect(labels['data-access']).toBe('Data access');
    // Neither depends on how the agent came to be, nor on the governed actions feature.
    for (const origin of ['Deployed', 'Registered'] as const) {
      for (const governedActions of [true, false]) {
        const ids = visibleTabs(origin, { governedActions }).map((t) => t.id);
        expect(ids).toEqual(expect.arrayContaining(['posture', 'data-access']));
        expect(ids.indexOf('posture')).toBe(ids.indexOf('evaluations') + 1);
        expect(ids.indexOf('data-access')).toBe(ids.indexOf('posture') + 1);
      }
    }
    expect(ALL_TABS.filter((t) => t.id === 'posture' || t.id === 'data-access').every((t) => !t.deployedOnly && !t.governedOnly)).toBe(true);
  });

  it('adds Containment only when governed actions are on', () => {
    expect(visibleTabs('Deployed', { governedActions: true }).map((t) => t.id)).toEqual([
      'overview', 'tool-subscriptions', 'deployment', 'traces', 'cost', 'evaluations', 'posture', 'data-access', 'containment',
    ]);
    expect(visibleTabs('Registered', { governedActions: true }).map((t) => t.id)).toContain('containment');
  });

  it('has no access-grant or test-invoke surface', () => {
    expect(ALL_TABS.map((t) => t.id)).not.toEqual(expect.arrayContaining(['access', 'mcp-servers']));
    // The access-grant tab of the console this portal derives from is `AccessTab`, as a whole
    // name. The one name on the page that ends the same way is the read-only data access tab.
    expect(pageSrc).not.toMatch(/InvokePanel|\bAccessTab\b/);
    expect([...new Set(pageSrc.match(/\w*AccessTab\b/g))]).toEqual(['DataAccessTab']);
  });

  it('asks the API nothing about posture or data access for an agent in an account with no reader role', () => {
    expect(pageSrc).toContain("noReader ? <NoReaderCard body={noReaderSentence('its security posture')} /> : <PostureTab agentId={agent.id} />");
    expect(pageSrc).toContain("noReader ? <NoReaderCard body={noReaderSentence('what its role can reach')} /> : <DataAccessTab agentId={agent.id} />");
    expect(pageSrc.match(/<PostureTab\b/g)).toHaveLength(1);
    expect(pageSrc.match(/<DataAccessTab\b/g)).toHaveLength(1);
  });

  it('shows Deployment only for agents the factory deployed', () => {
    expect(visibleTabs('Deployed').map((t) => t.id)).toContain('deployment');
    expect(visibleTabs('Registered').map((t) => t.id)).not.toContain('deployment');
  });

  it('wraps the tab bar when the tabs do not fit, so that none is hidden off the side of a narrow window', () => {
    // With Containment an agent has nine tabs, which is wider than a 1024 pixel window.
    expect(visibleTabs('Deployed', { governedActions: true })).toHaveLength(9);
    const bar = uiSrc.slice(uiSrc.indexOf('export function TabBar'));
    expect(bar).toMatch(/className="flex flex-wrap [^"]*\bmax-w-full"\s+role="tablist"/);
    expect(bar.slice(0, bar.indexOf('role="tablist"'))).not.toContain('overflow-x-auto');
  });

  it('renders a branch for every tab id', () => {
    for (const tab of ALL_TABS.filter((t) => t.id !== 'evaluations')) {
      expect(pageSrc).toContain(`activeTab.id === '${tab.id}'`);
    }
    expect(pageSrc).toContain('<EvaluationsTab');
  });
});

describe('the keyboard focus after a link inside a tab changed the tab', () => {
  it('goes to the selected tab when the shown tab changed and nothing holds the focus', () => {
    // "See Security posture" on the Overview is removed with the Overview, and the focus with it.
    expect(movesFocusToSelectedTab('overview', 'posture', false)).toBe(true);
    expect(movesFocusToSelectedTab('posture', 'overview', false)).toBe(true);
  });

  it('is left where it is while an element holds it: a pressed tab keeps the focus', () => {
    expect(movesFocusToSelectedTab('overview', 'posture', true)).toBe(false);
  });

  it('is not moved by a page that loads, by a tab that stays, or while no agent is shown', () => {
    expect(movesFocusToSelectedTab(null, 'posture', false)).toBe(false);
    expect(movesFocusToSelectedTab(null, 'overview', false)).toBe(false);
    expect(movesFocusToSelectedTab('posture', 'posture', false)).toBe(false);
    expect(movesFocusToSelectedTab('posture', null, false)).toBe(false);
    expect(movesFocusToSelectedTab(null, null, false)).toBe(false);
  });

  it('is wired on the agent page: the tab on screen is watched, and the bar hands out the selected tab’s button', () => {
    expect(pageSrc).toContain("const shownTab = agent ? resolveTab(visibleTabs(agent.origin, { governedActions }), searchParams.get('tab')).id : null;");
    expect(pageSrc).toContain('const selectedTab = useRef<HTMLButtonElement>(null);');
    expect(pageSrc).toContain('if (movesFocusToSelectedTab(previous, shownTab, focused !== null && focused !== document.body)) selectedTab.current?.focus();');
    expect(pageSrc).toContain('}, [shownTab]);');
    expect(pageSrc).toContain('activeRef={selectedTab}');
    // The hook runs on every render of the page: it stands before the first early return.
    expect(pageSrc.indexOf('}, [shownTab]);')).toBeLessThan(pageSrc.indexOf('if (loading && !agent) {'));
    const bar = uiSrc.slice(uiSrc.indexOf('export function TabBar'));
    expect(bar).toContain('ref={active === tab.id ? activeRef : undefined}');
    expect(bar).toContain('activeRef?: Ref<HTMLButtonElement>;');
  });

  it('covers the two links of the Overview that lead to the Security posture tab', () => {
    expect(pageSrc.match(/<Link to="\?tab=posture"/g)).toHaveLength(2);
    // No other link on the page changes the tab: each would rely on the same rule.
    expect(pageSrc.match(/<Link to="\?tab=/g)).toHaveLength(2);
  });
});

describe('resolveTab', () => {
  const tabs = visibleTabs('Registered');
  it('returns the requested tab when it is visible', () => {
    expect(resolveTab(tabs, 'cost').id).toBe('cost');
  });
  it('falls back to the first tab for an unknown, hidden or absent id', () => {
    expect(resolveTab(tabs, 'deployment').id).toBe('overview');
    expect(resolveTab(tabs, 'containment').id).toBe('overview');
    expect(resolveTab(tabs, 'nope').id).toBe('overview');
    expect(resolveTab(tabs, null).id).toBe('overview');
  });
});
