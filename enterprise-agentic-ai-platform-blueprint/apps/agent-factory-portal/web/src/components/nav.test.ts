// SPDX-License-Identifier: Apache-2.0
// Derived from Agentic Governance Platform (Apache-2.0); modified for the Agent Factory Portal.
import { describe, expect, it } from 'vitest';
import appSrc from '../App.tsx?raw';
import { COST_OVERVIEW_ROLES, isShownFleetCost, offersCostOverview, readsFleetCost } from './cost/costAccess';
import { offersProposals } from './governance/proposalAccess';
import { COST, PORTAL_NAV, PROPOSALS, isNavItemActive, navRoutes, portalNav } from './nav';
import sidebarSrc from './Sidebar.tsx?raw';

// The API's own list of who reads the cost overview, when its source is in the tree beside the front end.
const apiSources = import.meta.glob('../../../api/portal_api/authorities.py', { query: '?raw', import: 'default', eager: true }) as Record<string, string>;
const apiAuthorities = Object.values(apiSources)[0] ?? '';

/** The roles a module of the API assigns to a name as `NAME = frozenset({...})`, sorted. Null when it assigns none. */
function rolesOf(source: string, name: string): string[] | null {
  const found = new RegExp(`^${name} = frozenset\\(\\{([^}]*)\\}\\)`, 'm').exec(source);
  return found ? [...found[1].matchAll(/"([a-z_]+)"/g)].map((match) => match[1]).sort() : null;
}

describe('PORTAL_NAV', () => {
  it('groups the screens by plane, in order', () => {
    expect(PORTAL_NAV.map((s) => s.label)).toEqual(['Developer experience', 'Assurance and operations', 'Platform control', 'Resources']);
    expect(PORTAL_NAV[0].items.map((i) => i.label)).toEqual(['My agents', 'Golden paths', 'Onboard an agent']);
    expect(PORTAL_NAV[1].items.map((i) => i.label)).toEqual([
      'Fleet',
      'Agents',
      'Tool gateways',
      'Access graph',
      'Observability',
      'Release evidence',
    ]);
    expect(PORTAL_NAV[2].items.map((i) => i.label)).toEqual(['Governance catalog']);
    expect(PORTAL_NAV[3].items.map((i) => i.label)).toEqual(['Documentation']);
  });

  it('has unique destinations, each with a route in the application', () => {
    const routes = navRoutes();
    expect(new Set(routes).size).toBe(routes.length);
    for (const to of routes) {
      expect(appSrc).toContain(`path="${to}"`);
    }
  });

  it('offers nothing from the screens that were removed', () => {
    const routes = navRoutes().join(' ');
    expect(routes).not.toMatch(/ops|marketplace|admin|studio|new/);
    expect(appSrc).not.toMatch(/path="[^"]*\/(new|create|admin|ops)\b/);
  });
});

describe('portalNav', () => {
  it('is exactly the read-only navigation when governed actions are off', () => {
    expect(portalNav({ governedActions: false, approver: true })).toBe(PORTAL_NAV);
    expect(navRoutes(portalNav({ governedActions: false, approver: true }))).not.toEqual(
      expect.arrayContaining(['/registrations', '/approvals']),
    );
  });

  it('adds Registrations under Platform control when they are on, and Approvals for approvers only', () => {
    const labels = (approver: boolean) =>
      portalNav({ governedActions: true, approver }).find((s) => s.id === 'platform-control')!.items.map((i) => i.label);
    expect(labels(false)).toEqual(['Governance catalog', 'Registrations']);
    expect(labels(true)).toEqual(['Governance catalog', 'Registrations', 'Approvals']);
  });
});

describe('the Proposals page in the menu', () => {
  const control = (opts: Parameters<typeof portalNav>[0]) => portalNav(opts).find((s) => s.id === 'platform-control')!.items.map((i) => i.label);

  it('stands under Platform control, after the other governed entries, when it is asked for', () => {
    expect(control({ governedActions: true, approver: false, proposals: true })).toEqual(['Governance catalog', 'Registrations', 'Proposals']);
    expect(control({ governedActions: true, approver: true, proposals: true })).toEqual(['Governance catalog', 'Registrations', 'Approvals', 'Proposals']);
    expect(PROPOSALS).toMatchObject({ to: '/proposals', label: 'Proposals' });
  });

  it('is not listed unless it is asked for, and never without governed actions', () => {
    expect(control({ governedActions: true, approver: true })).toEqual(['Governance catalog', 'Registrations', 'Approvals']);
    expect(control({ governedActions: true, approver: true, proposals: false })).not.toContain('Proposals');
    expect(portalNav({ governedActions: false, approver: true, proposals: true })).toBe(PORTAL_NAV);
    expect(navRoutes(portalNav({ governedActions: false, approver: false, proposals: true, cost: true }))).not.toContain('/proposals');
    expect(navRoutes()).not.toContain('/proposals');
  });

  it('has a route in the application, fetched when first opened, that exists only with both switches', () => {
    expect(appSrc).toContain('{changeProposals && <Route path="/proposals/*" element={<Proposals />} />}');
    expect(appSrc).toContain("const Proposals = lazy(() => import('./actions/Proposals'));");
    expect(appSrc).toContain('const changeProposals = governedActions && config.features.changeProposals === true;');
    expect(appSrc).not.toMatch(/import Proposals from/);
    expect(appSrc.indexOf('<Route path="/proposals/*"')).toBeGreaterThan(appSrc.indexOf('<PageErrorBoundary>'));
    expect(appSrc.indexOf('<Route path="/proposals/*"')).toBeLessThan(appSrc.indexOf('</PageErrorBoundary>'));
  });

  it('is asked for by the sidebar only for a deployment that takes proposals and a person who may make or decide one', () => {
    expect(sidebarSrc).toContain('proposals: offersProposals(features, currentUser),');
    const features = { governedActions: true, changeProposals: true };
    expect(offersProposals(features, { can_propose: true, portal_role: 'developer' })).toBe(true);
    expect(offersProposals(features, { can_decide_proposals: true, portal_role: 'approver' })).toBe(true);
    expect(offersProposals(features, { portal_role: 'readonly' })).toBe(false);
    expect(offersProposals({ governedActions: true }, { can_propose: true })).toBe(false);
  });

  it('lights up for its own address and for a proposal’s page', () => {
    expect(isNavItemActive(PROPOSALS, '/proposals')).toBe(true);
    expect(isNavItemActive(PROPOSALS, '/proposals/p-0001')).toBe(true);
    expect(isNavItemActive(PROPOSALS, '/proposals-archive')).toBe(false);
  });
});

describe('developer experience', () => {
  it('is offered whether governed actions are on or off, to every role: its three screens only read', () => {
    for (const governedActions of [false, true]) {
      const first = portalNav({ governedActions, approver: false })[0];
      expect(first.id).toBe('developer-experience');
      expect(first.items.map((i) => i.to)).toEqual(['/my-agents', '/golden-paths', '/onboarding']);
    }
  });

  it('does not light up Agents for My agents, nor My agents for Agents', () => {
    const myAgents = PORTAL_NAV[0].items[0];
    const agents = PORTAL_NAV[1].items[1];
    expect(isNavItemActive(myAgents, '/my-agents')).toBe(true);
    expect(isNavItemActive(myAgents, '/agents')).toBe(false);
    expect(isNavItemActive(agents, '/my-agents')).toBe(false);
  });
});

describe('the Cost page in the menu', () => {
  const labels = (opts: Parameters<typeof portalNav>[0]) => portalNav(opts).find((s) => s.id === 'assurance-operations')!.items.map((i) => i.label);
  const BASE = { governedActions: false, approver: false };

  it('is not listed unless it is asked for: the menu is then exactly what it was', () => {
    expect(portalNav(BASE)).toBe(PORTAL_NAV);
    expect(portalNav({ ...BASE, cost: false })).toBe(PORTAL_NAV);
    expect(navRoutes(portalNav({ governedActions: true, approver: true }))).not.toContain('/cost');
    expect(navRoutes()).not.toContain('/cost');
  });

  it('stands under Assurance and operations, after Observability, when it is asked for', () => {
    expect(labels({ ...BASE, cost: true })).toEqual(['Fleet', 'Agents', 'Tool gateways', 'Access graph', 'Observability', 'Cost', 'Release evidence']);
    expect(COST).toMatchObject({ to: '/cost', label: 'Cost' });
    // Nothing else moves, and the other sections are the same objects.
    const withCost = portalNav({ ...BASE, cost: true });
    expect(withCost.map((s) => s.id)).toEqual(PORTAL_NAV.map((s) => s.id));
    expect(withCost[0]).toBe(PORTAL_NAV[0]);
    expect(withCost[2]).toBe(PORTAL_NAV[2]);
    expect(PORTAL_NAV[1].items.map((i) => i.label)).not.toContain('Cost');
  });

  it('goes together with the governed actions entries', () => {
    const sections = portalNav({ governedActions: true, approver: true, cost: true });
    expect(sections.find((s) => s.id === 'platform-control')!.items.map((i) => i.label)).toEqual(['Governance catalog', 'Registrations', 'Approvals']);
    expect(sections.find((s) => s.id === 'assurance-operations')!.items.map((i) => i.label)).toContain('Cost');
    const routes = navRoutes(sections);
    expect(new Set(routes).size).toBe(routes.length);
  });

  it('has a route in the application, fetched when first opened and inside the boundary of the pages', () => {
    expect(appSrc).toContain('<Route path="/cost" element={<CostOverview />} />');
    expect(appSrc).toContain("const CostOverview = lazy(() => import('./components/cost/CostOverview'));");
    expect(appSrc).not.toMatch(/import CostOverview from/);
    expect(appSrc.indexOf('<Route path="/cost"')).toBeGreaterThan(appSrc.indexOf('<PageErrorBoundary>'));
    expect(appSrc.indexOf('<Route path="/cost"')).toBeLessThan(appSrc.indexOf('</PageErrorBoundary>'));
  });

  it('is asked for by the sidebar only for a deployment that collects cost and a role that may read its overview', () => {
    expect(sidebarSrc).toContain('cost: offersCostOverview(features, currentUser),');
    expect(appSrc).toContain('cost: config.features.cost === true,');
  });

  it('lights up for its own address only', () => {
    expect(isNavItemActive(COST, '/cost')).toBe(true);
    expect(isNavItemActive(COST, '/cost-centre')).toBe(false);
    expect(isNavItemActive(COST, '/')).toBe(false);
  });
});

describe('who the menu offers the Cost page to', () => {
  it('is the finops and the platform role, as the API answers the overview to them', () => {
    expect([...COST_OVERVIEW_ROLES]).toEqual(['finops', 'platform']);
    for (const role of COST_OVERVIEW_ROLES) expect(readsFleetCost(role)).toBe(true);
  });

  it('is no other role, and nobody whose role is not known', () => {
    for (const role of ['developer', 'security', 'sre', 'approver', 'registrar', 'readonly', 'FinOps', 'platform-admin', '', null, undefined]) {
      expect(readsFleetCost(role)).toBe(false);
    }
  });

  it('takes the API’s own word for it, which looks at every group of the caller', () => {
    // A member of a finops group whose role is another one is shown the cost of the fleet.
    expect(isShownFleetCost({ portal_role: 'approver', can_read_fleet_cost: true })).toBe(true);
    expect(isShownFleetCost({ portal_role: 'developer', can_read_fleet_cost: true })).toBe(true);
    // And the API's refusal stands whatever the role reads.
    expect(isShownFleetCost({ portal_role: 'finops', can_read_fleet_cost: false })).toBe(false);
    expect(isShownFleetCost({ portal_role: 'platform', can_read_fleet_cost: false })).toBe(false);
  });

  it('falls back on the role only when the profile carries no such word', () => {
    expect(isShownFleetCost({ portal_role: 'finops' })).toBe(true);
    expect(isShownFleetCost({ portal_role: 'developer' })).toBe(false);
    // Anything but a boolean is no word of the API.
    for (const value of ['true', 1, null, undefined]) {
      expect(isShownFleetCost({ portal_role: 'developer', can_read_fleet_cost: value })).toBe(false);
      expect(isShownFleetCost({ portal_role: 'platform', can_read_fleet_cost: value })).toBe(true);
    }
    for (const user of [null, undefined, {}]) expect(isShownFleetCost(user)).toBe(false);
  });

  it('reads the role where the profile carries the API’s own role word, not the console’s three-level word (W5R-09)', () => {
    // `/users/me` says `role: "viewer"` and `portal_role: "finops"` for a member of a finops group:
    // the lists of the API's authorities are written in the second word.
    const profile = (fields: Record<string, unknown>) => fields;
    expect(isShownFleetCost(profile({ role: 'viewer', portal_role: 'finops' }))).toBe(true);
    expect(isShownFleetCost(profile({ role: 'admin', portal_role: 'platform' }))).toBe(true);
    expect(offersCostOverview({ cost: true }, profile({ role: 'viewer', portal_role: 'finops' }))).toBe(true);
    // The console's word is not one of them, whatever it says: it never stands in for the role.
    for (const role of ['finops', 'platform', 'admin', 'viewer']) {
      expect(isShownFleetCost(profile({ role }))).toBe(false);
      expect(isShownFleetCost(profile({ role, portal_role: 'developer' }))).toBe(false);
    }
    // A role word that is not a text names no role.
    for (const portal_role of [7, null, undefined, {}]) expect(isShownFleetCost({ portal_role })).toBe(false);
  });

  it('needs the deployment to collect cost and the caller to be shown it: either alone is not enough', () => {
    expect(offersCostOverview({ cost: true }, { portal_role: 'finops', can_read_fleet_cost: true })).toBe(true);
    expect(offersCostOverview({ cost: true }, { portal_role: 'approver', can_read_fleet_cost: true })).toBe(true);
    expect(offersCostOverview({ cost: true }, { portal_role: 'platform' })).toBe(true);
    // The caller without the feature, and the feature without the caller.
    expect(offersCostOverview({ cost: false }, { portal_role: 'finops', can_read_fleet_cost: true })).toBe(false);
    expect(offersCostOverview({}, { portal_role: 'platform', can_read_fleet_cost: true })).toBe(false);
    expect(offersCostOverview({ cost: true }, { portal_role: 'developer', can_read_fleet_cost: false })).toBe(false);
    expect(offersCostOverview({ cost: true }, { portal_role: 'security' })).toBe(false);
    // Only the boolean true switches it on, and a caller who is not known is offered nothing.
    for (const value of ['true', 1, 'yes', {}]) expect(offersCostOverview({ cost: value }, { portal_role: 'finops', can_read_fleet_cost: true })).toBe(false);
    for (const user of [null, undefined, {}]) expect(offersCostOverview({ cost: true }, user)).toBe(false);
    for (const features of [null, undefined]) expect(offersCostOverview(features, { portal_role: 'finops' })).toBe(false);
  });

  // An API that does not serve the cost overview names no such list, and there is nothing to compare with.
  it.skipIf(rolesOf(apiAuthorities, 'COST_OVERVIEW_ROLES') === null)('is the API’s own list of the roles that are shown the cost of the fleet', () => {
    expect(rolesOf(apiAuthorities, 'COST_OVERVIEW_ROLES')).toEqual([...COST_OVERVIEW_ROLES].sort());
  });

  it('reads a list of roles from the API’s source as it is written, and nothing from a comment', () => {
    const sample = ['# COST_OVERVIEW_ROLES = frozenset({"nobody"})', 'COST_OVERVIEW_ROLES = frozenset({"platform", "finops"})', ''].join('\n');
    expect(rolesOf(sample, 'COST_OVERVIEW_ROLES')).toEqual(['finops', 'platform']);
    expect(rolesOf(sample, 'OVERVIEW_ROLES')).toBeNull();
    expect(rolesOf('', 'COST_OVERVIEW_ROLES')).toBeNull();
  });
});

describe('isNavItemActive', () => {
  const fleet = PORTAL_NAV[1].items[0];
  const agents = PORTAL_NAV[1].items[1];

  it('matches the home item exactly', () => {
    expect(isNavItemActive(fleet, '/')).toBe(true);
    expect(isNavItemActive(fleet, '/agents')).toBe(false);
  });

  it('matches a section and its children, but not a sibling with the same prefix', () => {
    expect(isNavItemActive(agents, '/agents')).toBe(true);
    expect(isNavItemActive(agents, '/agents/a-1')).toBe(true);
    expect(isNavItemActive(agents, '/agents-archive')).toBe(false);
  });
});
