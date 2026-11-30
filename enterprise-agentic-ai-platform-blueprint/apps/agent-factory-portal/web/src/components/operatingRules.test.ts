// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { describe, expect, it } from 'vitest';
import docsSrc from './Documentation.tsx?raw';
import { COST_RULE, ONBOARDING_RULE, PROPOSAL_RULE, operatingRules } from './operatingRules';

describe('operatingRules', () => {
  it('states six rules either way, and the same ones except for what the portal can do in a cell', () => {
    const off = operatingRules(false);
    const on = operatingRules(true);
    expect(off).toHaveLength(6);
    expect(on).toHaveLength(6);
    expect(on.filter((rule, i) => rule !== off[i])).toHaveLength(1);
    expect(on[0]).toBe(off[0]);
    expect(on[1]).toBe('A Workstream cell is changed only by its own pipeline.');
  });

  it('says either way that the onboarding intake creates nothing and that the portal holds no repository credential', () => {
    for (const governedActions of [false, true]) {
      expect(operatingRules(governedActions)[4]).toBe(ONBOARDING_RULE);
    }
    expect(ONBOARDING_RULE).toContain('creates nothing');
    expect(ONBOARDING_RULE).toContain('under their own identity');
    expect(ONBOARDING_RULE).toContain('holds no repository credential');
  });

  it('says either way where billed cost comes from, and that the portal changes no budget and activates no tag', () => {
    for (const governedActions of [false, true]) {
      expect(operatingRules(governedActions)[5]).toBe(COST_RULE);
    }
    expect(COST_RULE).toBe(
      'Billed cost is read from a snapshot that a scheduled collector takes from AWS Cost Explorer, never by a request of a page. The portal changes no budget and activates no cost allocation tag.',
    );
    // The rule is about what the portal does, so it holds also where no cost is collected.
    expect(COST_RULE).not.toMatch(/this deployment|is collected/);
  });

  it('says that the portal changes nothing while it is read-only', () => {
    expect(operatingRules(false)[2]).toBe(
      'Central visibility does not grant central write access. This portal never changes an agent, a tool gateway, a policy or a cell.',
    );
  });

  it('does not claim that with governed actions on: containment is named as the one exception, with its limits', () => {
    const rule = operatingRules(true)[2];
    expect(rule).not.toContain('never changes an agent');
    expect(rule).toContain('never deploys, edits or deletes');
    expect(rule).toContain('The one governed exception is containment');
    expect(rule).toContain('where a cell has given the portal that authority');
    expect(rule).toContain('It deletes nothing and a different person can release it.');
  });

  it('names release approval as the second governed exception where it is switched on, and says who deploys', () => {
    const rule = operatingRules(true, { releaseApproval: true })[2];
    expect(rule).not.toContain('The one governed exception is containment');
    expect(rule).toContain('There are two governed exceptions.');
    expect(rule).toContain('never deploys, edits or deletes');
    expect(rule).toContain('The pipeline deploys, not the portal');
    expect(rule).toContain('whoever proposed a change that was approved for the Workstream in the last 30 days cannot approve its release');
    // Containment is still said with its limits.
    expect(rule).toContain('It deletes nothing and a different person can release it.');
    // The twin: without the feature the rule is the one it was, and it adds no rule.
    expect(operatingRules(true, { releaseApproval: false })).toEqual(operatingRules(true));
    expect(operatingRules(true, { releaseApproval: true })).toHaveLength(6);
  });

  it('adds a seventh rule where change proposals are switched on: a proposal changes nothing until it is merged and the pipeline has run', () => {
    const rules = operatingRules(true, { changeProposals: true });
    expect(rules).toHaveLength(7);
    expect(rules[6]).toBe(PROPOSAL_RULE);
    expect(rules.slice(0, 6)).toEqual(operatingRules(true));
    expect(PROPOSAL_RULE).toContain('A change proposal changes nothing that is deployed.');
    expect(PROPOSAL_RULE).toContain('takes effect only when it is merged and the Workload pipeline has run with the new value');
    expect(PROPOSAL_RULE).toContain('The portal holds no repository credential and opens no pull request.');
    expect(operatingRules(true, { changeProposals: false })).toHaveLength(6);
  });

  it('counts neither without governed actions: the read-only rules stay what they were', () => {
    expect(operatingRules(false, { releaseApproval: true, changeProposals: true })).toEqual(operatingRules(false));
  });

  it('is what the Documentation page lists, by the feature flag', () => {
    expect(docsSrc).toContain('{operatingRules(governedActions, { releaseApproval, changeProposals }).map((rule) => (');
    // Every approval records a review date, so the page does not say that only some approvals count as a review.
    expect(docsSrc).toContain('A registration approved through the portal has a review date: the one it names, or a year from the');
    expect(docsSrc).toContain('approval when it names none or a later one.');
    expect(docsSrc).toContain('Approving a registration counts as a review too.');
    expect(docsSrc).not.toContain('names a review date counts as a review');
  });
});
