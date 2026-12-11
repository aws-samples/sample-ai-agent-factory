// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { describe, expect, it } from 'vitest';
import appSrc from '../App.tsx?raw';
import { FeaturesProvider } from '../config/features';
import { navRoutes } from './nav';

const sources = import.meta.glob('../**/*.{ts,tsx}', { query: '?raw', import: 'default', eager: true }) as Record<string, string>;
const production = Object.entries(sources).filter(([path]) => !path.endsWith('.test.ts'));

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

/**
 * The page at `/docs`, drawn through the import the application uses for it: the module is
 * fetched on demand and its default export is the page.
 */
async function documentationAt(path: string, governedActions = false): Promise<string> {
  const { default: Documentation } = await import('./Documentation');
  const routes = createElement(
    Routes,
    null,
    createElement(Route, { path: '/docs', element: createElement(Documentation) }),
    createElement(Route, { path: '*', element: createElement('p', null, 'Page not found') }),
  );
  return textOf(renderToStaticMarkup(createElement(MemoryRouter, { initialEntries: [path] }, createElement(FeaturesProvider, { value: { governedActions } }, routes))));
}

describe('the Documentation route', () => {
  it('loads the page when it is first opened, as the other screens that are not needed at the start', () => {
    expect(appSrc).toContain("const Documentation = lazy(() => import('./components/Documentation'));");
    expect(appSrc).not.toMatch(/import Documentation from/);
    // Nothing else imports the page, so it is not part of what every visit downloads.
    const importers = production.filter(([, text]) => /from '[^']*\/Documentation'|import\('[^']*\/Documentation'\)/.test(text)).map(([path]) => path);
    expect(importers).toEqual(['../App.tsx']);
  });

  it('keeps its address, inside the fallback that is shown while a screen loads', () => {
    expect(navRoutes()).toContain('/docs');
    const route = '<Route path="/docs" element={<Documentation />} />';
    expect(appSrc.match(/<Route path="\/docs"/g)).toHaveLength(1);
    const suspense = appSrc.indexOf('<Suspense fallback={<RouteFallback />}>');
    expect(suspense).toBeGreaterThan(-1);
    expect(appSrc.indexOf(route)).toBeGreaterThan(suspense);
    expect(appSrc.indexOf(route)).toBeLessThan(appSrc.indexOf('</Suspense>'));
    // And inside the profile gate, like every other route.
    expect(appSrc.indexOf(route)).toBeGreaterThan(appSrc.indexOf('<ProfileGate>'));
    expect(appSrc.indexOf(route)).toBeLessThan(appSrc.indexOf('</ProfileGate>'));
  });

  it('has the page as the default export of its module, which is what loading on demand takes', async () => {
    const module = await import('./Documentation');
    expect(typeof module.default).toBe('function');
    expect(module.default.name).toBe('Documentation');
  });

  it('draws the page at /docs, and not at another address', async () => {
    const page = await documentationAt('/docs');
    expect(page.startsWith('Documentation')).toBe(true);
    for (const heading of ['The four planes', 'What each screen shows', 'Operating rules', 'Reading the inventory', 'Signing in and roles']) {
      expect(page).toContain(heading);
    }
    expect(await documentationAt('/docs/')).toContain('Operating rules');
    expect(await documentationAt('/documentation')).toBe('Page not found');
  });

  it('draws the governed actions section only when they are on', async () => {
    expect(await documentationAt('/docs', false)).not.toContain('Registrations, reviews and containment');
    expect(await documentationAt('/docs', true)).toContain('Registrations, reviews and containment');
  });
});

describe('what the portal says of signing in and of the groups in the profile menu', () => {
  it('says whose groups the profile menu lists, and that they can be ids', async () => {
    const page = await documentationAt('/docs');
    // The menu lists what the API's profile holds. With workforce sign-in those are what the
    // organization's identity source sent, which are ids with some sources: the page says so,
    // so that a person who is shown ids knows what they are.
    expect(page).toContain(
      'You sign in through the identity provider your organization configured for this deployment. The API decides your role and which tenants you can see.',
    );
    expect(page).toContain(
      'Your profile menu lists the groups the API read for you, as the identity provider sent them: names, or ids where it sends ids. They are shown for reference.',
    );
    // It names no product of the sign-in: which one a deployment uses is the deployment's.
    const section = page.slice(page.indexOf('Signing in and roles'));
    expect(section).not.toMatch(/Cognito|Entra|SAML|Identity Center/);
  });
});

describe('what the portal says the evidence document holds', () => {
  const CONTENTS =
    'the agent, its registration and decisions, reviews, containment, risk, tool gateway policy hashes, the latest release, security posture, data access, and what could not be read.';
  const SHOWN = 'The findings of the security services and the names of the data stores are in the document only if you are shown them on the agent’s tabs.';

  it('names the security posture and the data access sections on the Documentation page, and what they hold', async () => {
    const page = await documentationAt('/docs');
    expect(page).toContain(`Download evidence on an agent’s page saves one JSON document about that agent for an auditor: ${CONTENTS}`);
    expect(page).toContain('The security posture section holds the state and the counts of each security service, what was read of the Runtime itself and the risk reasons that rest on these reads.');
    expect(page).toContain(
      'The data access section holds what the registration declares about data beside what the role the Runtime runs as can reach, the differences between the two, and what was not evaluated.',
    );
    expect(page).toContain(SHOWN);
    expect(page).toContain(
      'Of a finding the document holds the id, type, title, severity and status, never the body. The role the Runtime runs as, its container image, the text of a policy and anything from inside a data store are never in the document.',
    );
    // The list is said once, and the sentences do not run together.
    expect(page.split('saves one JSON document').length).toBe(2);
    expect(page).not.toMatch(/[a-z]\.[A-Z]/);
  });

  it('names them in the note under the Download evidence button too', async () => {
    const { default: EvidenceDownload } = await import('./governance/EvidenceDownload');
    const markup = renderToStaticMarkup(createElement(EvidenceDownload, { agentId: 'a1', agentName: 'alpha-agent' }));
    const drawn = textOf(markup);
    expect(drawn.startsWith('Download evidence One JSON document for an auditor: ')).toBe(true);
    expect(drawn).toContain(`One JSON document for an auditor: ${CONTENTS} ${SHOWN}`);
    // The note is what the button is described by.
    expect(markup).toMatch(/<button[^>]*aria-describedby="evidence-note"/);
    expect(markup).toMatch(/<p id="evidence-note"[^>]*>One JSON document for an auditor: /);
  });

  it('says the same list in both places', async () => {
    const page = await documentationAt('/docs');
    const { default: EvidenceDownload } = await import('./governance/EvidenceDownload');
    const note = textOf(renderToStaticMarkup(createElement(EvidenceDownload, { agentId: 'a1', agentName: 'alpha-agent' })));
    const listed = (text: string) => text.slice(text.indexOf('for an auditor: ') + 'for an auditor: '.length).split('. ')[0];
    expect(listed(page)).toBe(listed(note));
    expect(listed(page)).toBe(CONTENTS.slice(0, -1));
  });
});
