// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it } from 'vitest';
import { FeaturesProvider, type PortalFeatures } from '../config/features';
import { PROPOSALS_DOC, PROPOSALS_SCREEN, RELEASE_APPROVAL_DOC, RELEASE_EVIDENCE_WITH_APPROVAL, withDecisionScreens } from './decisionDocs';
import { PROPOSAL_EFFECT_NOTE } from './governance/proposalAccess';
import { PROPOSAL_RULE } from './operatingRules';

/** The text of a rendered page: its markup without the tags, as one line. */
function textOf(markup: string): string {
  return markup
    .replace(/<[^>]+>/g, ' ')
    .replace(/&#x27;/g, "'")
    .replace(/&quot;/g, '"')
    .replace(/&amp;/g, '&')
    .replace(/\s+/g, ' ')
    .replace(/ ([.,:;])/g, '$1')
    .trim();
}

async function documentation(features: PortalFeatures): Promise<string> {
  const { default: Documentation } = await import('./Documentation');
  return textOf(
    renderToStaticMarkup(createElement(MemoryRouter, { initialEntries: ['/docs'] }, createElement(FeaturesProvider, { value: features }, createElement(Documentation)))),
  );
}

const SCREENS = [
  { to: '/release-evidence', name: 'Release evidence', text: 'Evaluation runs and the release-gate result recorded for an agent’s builds.' },
  { to: '/registrations', name: 'Registrations', text: 'Governance records for agents.' },
];

describe('the screens the Documentation page lists', () => {
  it('are unchanged without either feature', () => {
    expect(withDecisionScreens(SCREENS, {})).toEqual(SCREENS);
    expect(withDecisionScreens(SCREENS, { releaseApproval: false, changeProposals: false })).toEqual(SCREENS);
  });

  it('say what the Release evidence shows with release approval, and list Proposals last with change proposals', () => {
    const both = withDecisionScreens(SCREENS, { releaseApproval: true, changeProposals: true });
    expect(both.map((screen) => screen.to)).toEqual(['/release-evidence', '/registrations', '/proposals']);
    expect(both[0].text).toBe(RELEASE_EVIDENCE_WITH_APPROVAL);
    expect(both[2]).toBe(PROPOSALS_SCREEN);
    // Each alone changes only its own part.
    expect(withDecisionScreens(SCREENS, { releaseApproval: true })).toEqual([{ ...SCREENS[0], text: RELEASE_EVIDENCE_WITH_APPROVAL }, SCREENS[1]]);
    expect(withDecisionScreens(SCREENS, { changeProposals: true })).toEqual([...SCREENS, PROPOSALS_SCREEN]);
  });
});

describe('what the Documentation page says about the two governed decisions', () => {
  const ON = { governedActions: true, releaseApproval: true, changeProposals: true };

  it('says nothing of either in a deployment that has neither, with governed actions on or off', async () => {
    for (const features of [{ governedActions: false }, { governedActions: true }]) {
      const page = await documentation(features);
      expect(page).not.toContain('Release approval');
      expect(page).not.toContain('Change proposals');
      expect(page).not.toContain('Proposals');
      expect(page).not.toContain(PROPOSAL_RULE);
    }
  });

  it('counts neither without governed actions, whatever the two switches say', async () => {
    const page = await documentation({ governedActions: false, releaseApproval: true, changeProposals: true });
    expect(page).not.toContain('Release approval');
    expect(page).not.toContain('Change proposals');
    expect(page).toContain('This portal never changes an agent, a tool gateway, a policy or a cell.');
  });

  it('describes release approval where it is switched on: what a decision does, who takes it, and the two-person rule', async () => {
    const page = await documentation({ governedActions: true, releaseApproval: true });
    for (const paragraph of RELEASE_APPROVAL_DOC) expect(page).toContain(paragraph);
    expect(page).toContain(RELEASE_EVIDENCE_WITH_APPROVAL);
    expect(page).toContain('There are two governed exceptions.');
    expect(page).not.toContain('The one governed exception is containment');
    expect(RELEASE_APPROVAL_DOC.join(' ')).toContain('the pipeline deploys, not the portal');
    expect(RELEASE_APPROVAL_DOC.join(' ')).toContain('whoever proposed a change that was approved for the Workstream in the last 30 days cannot approve its release, and can still reject it');
    // The twin: change proposals are not described by it.
    expect(page).not.toContain('Change proposals');
  });

  it('describes change proposals where they are switched on, and ends on what a descriptor is and is not', async () => {
    const page = await documentation({ governedActions: true, changeProposals: true });
    for (const paragraph of PROPOSALS_DOC) expect(page).toContain(paragraph);
    expect(PROPOSALS_DOC[PROPOSALS_DOC.length - 1]).toBe(PROPOSAL_EFFECT_NOTE);
    expect(PROPOSALS_DOC[1]).toContain('The portal holds no repository credential and opens no pull request.');
    expect(page).toContain(PROPOSALS_SCREEN.text);
    expect(page).toContain(PROPOSAL_RULE);
    // The twin: release approval is not described by it, and the third rule is the one it was.
    expect(page).not.toContain('Release approval');
    expect(page).toContain('The one governed exception is containment');
  });

  it('describes both together, each once', async () => {
    const page = await documentation(ON);
    expect(page.split(RELEASE_APPROVAL_DOC[0]).length).toBe(2);
    expect(page.split(PROPOSAL_EFFECT_NOTE).length).toBe(2);
    expect(page).not.toMatch(/[a-z]\.[A-Z]/);
  });
});
