// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it } from 'vitest';
import { FeaturesProvider, type PortalFeatures } from '../../config/features';
import { navRoutes, portalNav } from '../nav';
import { BILLED_COST_DOC, COST_SCREEN, withCostScreen, type ScreenDoc } from './costDocs';
import { COST_LAG_NOTE } from './costView';

/** The text of the Documentation page for the given features: its markup without the tags, as one line. */
async function documentation(features: PortalFeatures): Promise<string> {
  const { default: Documentation } = await import('../Documentation');
  const markup = renderToStaticMarkup(
    createElement(MemoryRouter, { initialEntries: ['/docs'] }, createElement(FeaturesProvider, { value: features }, createElement(Documentation))),
  );
  return markup
    .replace(/<[^>]+>/g, ' ')
    .replace(/&#x27;/g, "'")
    .replace(/&quot;/g, '"')
    .replace(/&amp;/g, '&')
    .replace(/\s+/g, ' ')
    .replace(/ ([.,:;])/g, '$1')
    .trim();
}

const SCREENS: ScreenDoc[] = [
  { to: '/access-graph', name: 'Access graph', text: 'a' },
  { to: '/observability', name: 'Observability', text: 'b' },
  { to: '/release-evidence', name: 'Release evidence', text: 'c' },
];

describe('the Cost page among the screens the Documentation page lists', () => {
  it('stands after Observability where the deployment collects cost, as in the menu', () => {
    expect(withCostScreen(SCREENS, true).map((screen) => screen.to)).toEqual(['/access-graph', '/observability', '/cost', '/release-evidence']);
    const menu = navRoutes(portalNav({ governedActions: false, approver: false, cost: true }));
    expect(menu.indexOf('/cost')).toBe(menu.indexOf('/observability') + 1);
    // Without a screen to stand after, it is listed last.
    expect(withCostScreen([SCREENS[0]], true).map((screen) => screen.to)).toEqual(['/access-graph', '/cost']);
  });

  it('is not listed where it does not', () => {
    for (const cost of [false, undefined]) expect(withCostScreen(SCREENS, cost)).toEqual(SCREENS);
  });

  it('says who it is for, what it shows, and that a missing figure is never zero', () => {
    expect(COST_SCREEN.to).toBe('/cost');
    expect(COST_SCREEN.text.startsWith('For the finops and platform roles: ')).toBe(true);
    expect(COST_SCREEN.text).toContain('by agent, tenant, application and cost centre');
    expect(COST_SCREEN.text).toContain('A figure that does not exist reads “Not available” with the reason, never zero.');
  });

  it('is drawn on the page only with the feature', async () => {
    const withCost = await documentation({ governedActions: false, cost: true });
    expect(withCost).toContain(`Cost ${COST_SCREEN.text}`);
    expect(withCost.indexOf(COST_SCREEN.text)).toBeGreaterThan(withCost.indexOf('Traces, cost and token usage across the fleet for a date range.'));
    for (const features of [{ governedActions: false }, { governedActions: true }, { governedActions: false, cost: false }]) {
      expect(await documentation(features)).not.toContain(COST_SCREEN.text);
    }
  });
});

describe('what the Documentation page says about an agent’s Cost tab', () => {
  it('tells billed cost from usage, and says that billed cost comes from a snapshot and can lag', async () => {
    for (const features of [{ governedActions: false }, { governedActions: true, cost: true }]) {
      const page = await documentation(features);
      expect(page).toContain(`An agent’s Cost tab shows two things that come from different places. Billed cost ${BILLED_COST_DOC.billed} Usage ${BILLED_COST_DOC.usage}`);
    }
    expect(BILLED_COST_DOC.billed).toContain('opening the tab causes no AWS Cost Explorer request');
    expect(BILLED_COST_DOC.billed).toContain('shows no amount of zero');
    // The lag is the one the tab itself states.
    expect(COST_LAG_NOTE).toContain('up to 24 hours behind');
    expect(BILLED_COST_DOC.billed).toContain('It can be up to 24 hours behind, and the current month is an estimate.');
  });

  it('says that a figure needs the tags to be active cost allocation tags', () => {
    expect(BILLED_COST_DOC.billed).toContain('A figure exists only once the payer account has activated the tags as cost allocation tags.');
  });

  it('says whose cost the figure is: the two tags of the Runtime, in its account, and nothing of another account', () => {
    // The API's own sentence of what a figure covers says the same on the card.
    expect(BILLED_COST_DOC.billed).toContain('in the account of the agent’s Runtime, for the cost that carries the Runtime’s agent-id and tenant-id tags');
    expect(BILLED_COST_DOC.billed).toContain('What the agent uses in another account is not in the figure.');
    expect(BILLED_COST_DOC.billed).not.toMatch(/inference profile/);
  });
});
