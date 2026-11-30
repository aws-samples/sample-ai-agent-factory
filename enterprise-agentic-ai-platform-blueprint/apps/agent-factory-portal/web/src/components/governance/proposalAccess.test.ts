// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { describe, expect, it } from 'vitest';
import subscriptionsSrc from './AgentToolSubscriptionsTab.tsx?raw';
import policiesSrc from './CedarPoliciesTab.tsx?raw';
import {
  DECIDE_ROLES,
  PROPOSAL_EFFECT_NOTE,
  PROPOSAL_ENTRY_NOTE,
  PROPOSAL_KINDS,
  PROPOSE_ROLES,
  actingTenants,
  actsForTenant,
  mayDecide,
  mayPropose,
  offersProposal,
  offersProposals,
  proposableKinds,
  proposalFormPath,
  proposalsEnabled,
} from './proposalAccess';

// The API's own lists of who proposes and who decides, when its source names them beside the front end.
const apiSources = import.meta.glob('../../../../api/portal_api/authorities.py', { query: '?raw', import: 'default', eager: true }) as Record<string, string>;
const apiAuthorities = Object.values(apiSources)[0] ?? '';

/** The roles a module of the API assigns to a name as `NAME = frozenset({...})`, sorted. Null when it assigns none. */
function rolesOf(source: string, name: string): string[] | null {
  const found = new RegExp(`^${name} = frozenset\\(\\{([^}]*)\\}\\)`, 'm').exec(source);
  return found ? [...found[1].matchAll(/"([a-z_]+)"/g)].map((match) => match[1]).sort() : null;
}

const ON = { governedActions: true, changeProposals: true };

describe('who may propose and who may decide', () => {
  it('names the two kinds, and for each the roles of the design', () => {
    expect([...PROPOSAL_KINDS]).toEqual(['policy_mode', 'tool_subscription']);
    expect(PROPOSE_ROLES).toEqual({ policy_mode: ['platform', 'security'], tool_subscription: ['developer', 'platform'] });
    expect(DECIDE_ROLES).toEqual({ policy_mode: ['platform', 'security'], tool_subscription: ['approver', 'platform', 'security'] });
  });

  it('takes the API’s word first: without the boolean true nothing is offered, whatever the role', () => {
    for (const value of [false, 'true', 1, null, undefined]) {
      expect(mayPropose({ can_propose: value, portal_role: 'platform' })).toBe(false);
      expect(mayDecide({ can_decide_proposals: value, portal_role: 'platform' })).toBe(false);
    }
    for (const user of [null, undefined, {}]) {
      expect(mayPropose(user)).toBe(false);
      expect(mayDecide(user)).toBe(false);
    }
    // The twin: the same role with the API's word.
    expect(mayPropose({ can_propose: true, portal_role: 'platform' })).toBe(true);
    expect(mayDecide({ can_decide_proposals: true, portal_role: 'platform' })).toBe(true);
  });

  it('narrows the API’s word by the kind: a developer proposes tool subscriptions and no change of mode', () => {
    const developer = { can_propose: true, portal_role: 'developer' };
    expect(mayPropose(developer, 'tool_subscription')).toBe(true);
    expect(mayPropose(developer, 'policy_mode')).toBe(false);
    expect(proposableKinds(developer)).toEqual(['tool_subscription']);
    const security = { can_propose: true, portal_role: 'security' };
    expect(mayPropose(security, 'policy_mode')).toBe(true);
    expect(mayPropose(security, 'tool_subscription')).toBe(false);
    expect(proposableKinds({ can_propose: true, portal_role: 'platform' })).toEqual(['policy_mode', 'tool_subscription']);
  });

  it('narrows a decision the same way: an approver decides tool subscriptions and no change of mode', () => {
    const approver = { can_decide_proposals: true, portal_role: 'approver' };
    expect(mayDecide(approver, 'tool_subscription')).toBe(true);
    expect(mayDecide(approver, 'policy_mode')).toBe(false);
    for (const role of ['security', 'platform']) {
      expect(mayDecide({ can_decide_proposals: true, portal_role: role }, 'policy_mode')).toBe(true);
      expect(mayDecide({ can_decide_proposals: true, portal_role: role }, 'tool_subscription')).toBe(true);
    }
  });

  it('refuses a role the lists know when no list of the question names it, also when the API says yes', () => {
    // An approver proposes nothing, and a developer decides nothing: the link would lead to a refusal.
    expect(mayPropose({ can_propose: true, portal_role: 'approver' })).toBe(false);
    expect(proposableKinds({ can_propose: true, portal_role: 'approver' })).toEqual([]);
    expect(mayDecide({ can_decide_proposals: true, portal_role: 'developer' })).toBe(false);
  });

  it('does not narrow what it cannot judge: a profile without a portal role, and a role no list knows', () => {
    for (const portal_role of [undefined, null, '', '  ', 7, 'auditor']) {
      expect(proposableKinds({ can_propose: true, portal_role })).toEqual(['policy_mode', 'tool_subscription']);
      expect(mayDecide({ can_decide_proposals: true, portal_role }, 'policy_mode')).toBe(true);
    }
  });

  // An API without change proposals names no such lists, and there is nothing to compare with.
  it.skipIf(rolesOf(apiAuthorities, 'PROPOSE_POLICY_MODE_ROLES') === null)('is the API’s own lists, where the API names them', () => {
    expect(rolesOf(apiAuthorities, 'PROPOSE_POLICY_MODE_ROLES')).toEqual([...PROPOSE_ROLES.policy_mode].sort());
    expect(rolesOf(apiAuthorities, 'PROPOSE_TOOL_SUBSCRIPTION_ROLES')).toEqual([...PROPOSE_ROLES.tool_subscription].sort());
    expect(rolesOf(apiAuthorities, 'DECIDE_POLICY_MODE_ROLES')).toEqual([...DECIDE_ROLES.policy_mode].sort());
    expect(rolesOf(apiAuthorities, 'DECIDE_TOOL_SUBSCRIPTION_ROLES')).toEqual([...DECIDE_ROLES.tool_subscription].sort());
  });
});

describe('where the proposals are offered', () => {
  const proposer = { can_propose: true, portal_role: 'developer' };
  const decider = { can_decide_proposals: true, portal_role: 'approver' };

  it('needs both switches of the deployment: change proposals are part of the governed actions', () => {
    expect(proposalsEnabled(ON)).toBe(true);
    expect(proposalsEnabled({ governedActions: true })).toBe(false);
    expect(proposalsEnabled({ changeProposals: true })).toBe(false);
    expect(proposalsEnabled({ governedActions: false, changeProposals: true })).toBe(false);
    for (const value of ['true', 1, {}]) expect(proposalsEnabled({ governedActions: true, changeProposals: value })).toBe(false);
    for (const features of [null, undefined, {}]) expect(proposalsEnabled(features)).toBe(false);
  });

  it('lists the page in the menu for a person who may make or decide a proposal, and for nobody else', () => {
    expect(offersProposals(ON, proposer)).toBe(true);
    expect(offersProposals(ON, decider)).toBe(true);
    expect(offersProposals(ON, { can_propose: false, can_decide_proposals: false, portal_role: 'readonly' })).toBe(false);
    expect(offersProposals(ON, { portal_role: 'platform' })).toBe(false);
    expect(offersProposals(ON, null)).toBe(false);
    // The caller without the feature: nothing is listed.
    expect(offersProposals({ governedActions: true }, proposer)).toBe(false);
    expect(offersProposals({ governedActions: false, changeProposals: true }, decider)).toBe(false);
  });

  it('offers the way to the form by kind: only what the caller may propose, and only with the feature', () => {
    expect(offersProposal(ON, proposer, 'tool_subscription', 'ws1')).toBe(true);
    expect(offersProposal(ON, proposer, 'policy_mode', 'ws1')).toBe(false);
    expect(offersProposal(ON, decider, 'tool_subscription', 'ws1')).toBe(false);
    expect(offersProposal({ governedActions: true }, proposer, 'tool_subscription', 'ws1')).toBe(false);
  });

  it('reads the tenants the caller acts for from the profile: null for every tenant, and when the profile does not say', () => {
    expect(actingTenants({ registration_tenants: ['ws1', 'ws2'] })).toEqual(['ws1', 'ws2']);
    expect(actingTenants({ registration_tenants: ['*'] })).toBeNull();
    expect(actingTenants({ registration_tenants: null })).toBeNull();
    expect(actingTenants({})).toBeNull();
    expect(actingTenants(null)).toBeNull();
    expect(actingTenants({ registration_tenants: [] })).toEqual([]);
    expect(actingTenants({ registration_tenants: ['ws1', 7, null] })).toEqual(['ws1']);
  });

  it('offers the way to the form only for a tenant the caller acts for (W5R-03)', () => {
    // A security group whose tenant map holds ws1 reads the fleet, and proposes for ws1 only: the
    // API answers a proposal for any other tenant with 404, so the link to it would lead to a refusal.
    const security = { can_propose: true, portal_role: 'security', registration_tenants: ['ws1'] };
    expect(offersProposal(ON, security, 'policy_mode', 'ws1')).toBe(true);
    expect(offersProposal(ON, security, 'policy_mode', 'ws2')).toBe(false);
    expect(offersProposal(ON, security, 'policy_mode', 'hub9')).toBe(false);
    // A gateway or an agent that names no tenant is nobody's the caller acts for.
    for (const tenant of [null, undefined, '', '  ']) expect(offersProposal(ON, security, 'policy_mode', tenant)).toBe(false);
    expect(actsForTenant(security, ' ws1 ')).toBe(true);
    expect(actsForTenant(security, 'ws2')).toBe(false);
    // A caller who acts for no tenant at all is offered nothing.
    expect(offersProposal(ON, { ...security, registration_tenants: [] }, 'policy_mode', 'ws1')).toBe(false);
  });

  it('does not narrow by tenant what it cannot judge: every tenant, or a profile that does not say (W5R-03)', () => {
    // Twins of the refusal above: the platform role acts for every tenant, and a profile without the list says nothing.
    for (const registration_tenants of [['*'], null, undefined]) {
      const platform = { can_propose: true, portal_role: 'platform', registration_tenants };
      expect(offersProposal(ON, platform, 'policy_mode', 'ws2')).toBe(true);
      expect(offersProposal(ON, platform, 'tool_subscription', null)).toBe(true);
      expect(actsForTenant(platform, 'anything')).toBe(true);
    }
  });

  it('is asked on the two pages that lead to the form, each for its own kind and for the tenant of what is shown', () => {
    expect(policiesSrc).toContain("const proposable = (known === 'log_only' || known === 'enforce') && offersProposal(features, user, 'policy_mode', mcp.tenant_id);");
    expect(policiesSrc).toContain("proposalFormPath('policy_mode', { tenantId: mcp.tenant_id, gatewayId: mcp.id })");
    expect(subscriptionsSrc).toContain("const proposable = offersProposal(features, user, 'tool_subscription', agent.tenant_id);");
    expect(subscriptionsSrc).toContain("proposalFormPath('tool_subscription', { tenantId: agent.tenant_id, agentRef: agent.id })");
    // Both say beside the link what a proposal is, and neither page makes a request of the feature.
    for (const source of [policiesSrc, subscriptionsSrc]) {
      expect(source).toContain('{PROPOSAL_ENTRY_NOTE}');
      expect(source).not.toMatch(/proposalsApi|from '[^']*\/actions\//);
    }
    // The policies page still says that nothing is changed from it.
    expect(policiesSrc).toContain('They cannot be changed from this portal.');
  });
});

describe('the address of the form', () => {
  it('carries the kind and what is known of where the person came from', () => {
    expect(proposalFormPath('policy_mode', { tenantId: 'ws1', gatewayId: 'gw-1' })).toBe('/proposals/new?kind=policy_mode&tenant=ws1&gateway=gw-1');
    expect(proposalFormPath('tool_subscription', { tenantId: 'ws1', agentRef: 'Rec0000000A1' })).toBe('/proposals/new?kind=tool_subscription&tenant=ws1&agent=Rec0000000A1');
    expect(proposalFormPath('tool_subscription')).toBe('/proposals/new?kind=tool_subscription');
  });

  it('leaves out what is not known, and encodes what it carries', () => {
    expect(proposalFormPath('policy_mode', { tenantId: null, agentRef: '  ', gatewayId: undefined })).toBe('/proposals/new?kind=policy_mode');
    expect(proposalFormPath('policy_mode', { tenantId: 'a b&c' })).toBe('/proposals/new?kind=policy_mode&tenant=a+b%26c');
  });
});

describe('what a proposal is, said wherever one is offered', () => {
  it('says that a descriptor takes effect only when it is merged and the pipeline has run', () => {
    for (const note of [PROPOSAL_EFFECT_NOTE, PROPOSAL_ENTRY_NOTE]) {
      expect(note).toMatch(/takes effect only when the descriptor is merged/);
      expect(note).toContain('the Workload pipeline has run with the new value');
    }
    expect(PROPOSAL_EFFECT_NOTE).toContain('A proposal changes nothing that is deployed.');
  });

  it('says where the pipeline takes the two values from today, by the two context keys', () => {
    expect(PROPOSAL_EFFECT_NOTE).toContain('agenticai/gatewayPolicyEngineMode');
    expect(PROPOSAL_EFFECT_NOTE).toContain('agenticai/gaRegistryExpectedToolIds');
    expect(PROPOSAL_EFFECT_NOTE).toContain('not from a file in the repository');
    expect(PROPOSAL_EFFECT_NOTE).toContain('the person who operates the pipeline applies a merged descriptor there');
  });
});
