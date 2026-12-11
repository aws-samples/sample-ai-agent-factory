// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { createElement, isValidElement, type ReactElement, type ReactNode } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import appSrc from '../../App.tsx?raw';
import PageErrorBoundary, {
  PAGE_LOAD_FAILED_BODY,
  PAGE_LOAD_FAILED_TITLE,
  PAGE_RELOAD_LABEL,
  PageBoundary,
  PageLoadFailure,
  afterAddress,
  afterFailure,
  boundaryAddress,
  reloadPortal,
  type PageBoundaryState,
} from './PageBoundary';

/** The state after React has merged what a rule returned, as it does for a class component. */
function merged(state: PageBoundaryState, change: Partial<PageBoundaryState> | null): PageBoundaryState {
  return change ? { ...state, ...change } : state;
}

/** A draw of the boundary for an address: what `getDerivedStateFromProps` makes of the state. */
function drawnAt(address: string, state: PageBoundaryState): PageBoundaryState {
  return merged(state, PageBoundary.getDerivedStateFromProps({ address, children: null }, state));
}

/** A fault below the boundary: what `getDerivedStateFromError` makes of the state. */
function failed(state: PageBoundaryState): PageBoundaryState {
  return merged(state, PageBoundary.getDerivedStateFromError());
}

/** Every element of a tree of React elements, the given one included. */
function elementsOf(node: ReactNode): ReactElement<Record<string, unknown>>[] {
  if (Array.isArray(node)) return node.flatMap(elementsOf);
  if (!isValidElement<Record<string, unknown>>(node)) return [];
  return [node, ...elementsOf(node.props.children as ReactNode)];
}

describe('the two rules of the page boundary', () => {
  const START: PageBoundaryState = { address: '/docs', failed: false };

  it('keeps a failure for the address it happened at', () => {
    expect(afterFailure()).toEqual({ failed: true });
    const down = failed(START);
    expect(down).toEqual({ address: '/docs', failed: true });
    // React draws the boundary again after the failure, for the same address: it stays failed,
    // so the page that failed is not drawn again and again.
    expect(afterAddress('/docs', down)).toBeNull();
    expect(drawnAt('/docs', down)).toEqual({ address: '/docs', failed: true });
    expect(drawnAt('/docs', drawnAt('/docs', down)).failed).toBe(true);
  });

  it('lets go when the address changes', () => {
    const down = failed(START);
    expect(afterAddress('/agents', down)).toEqual({ address: '/agents', failed: false });
    expect(drawnAt('/agents', down)).toEqual({ address: '/agents', failed: false });
    // Back at the address that failed, the page is tried again: the failure is not remembered.
    expect(drawnAt('/docs', drawnAt('/agents', down))).toEqual({ address: '/docs', failed: false });
  });

  it('changes nothing for a page that works, at the same address or at another', () => {
    // The twin of the two rules above: without a failure there is nothing to keep or to let go.
    expect(afterAddress('/docs', START)).toBeNull();
    expect(drawnAt('/docs', START)).toBe(START);
    expect(drawnAt('/agents', START)).toEqual({ address: '/agents', failed: false });
  });

  it('fails again when the page of the new address fails too', () => {
    const again = failed(drawnAt('/observability', failed(START)));
    expect(again).toEqual({ address: '/observability', failed: true });
    expect(drawnAt('/', again).failed).toBe(false);
  });

  it('are the ones the class hands to React', () => {
    expect(PageBoundary.getDerivedStateFromError()).toEqual(afterFailure());
    const down = failed(START);
    expect(PageBoundary.getDerivedStateFromProps({ address: '/agents', children: null }, down)).toEqual(afterAddress('/agents', down));
    expect(PageBoundary.getDerivedStateFromProps({ address: '/docs', children: null }, down)).toBeNull();
  });
});

describe('the address a failure belongs to', () => {
  it('is the path with the query string, so that another tab of an agent’s page is another address', () => {
    expect(boundaryAddress({ pathname: '/agents/a1', search: '' })).toBe('/agents/a1');
    expect(boundaryAddress({ pathname: '/agents/a1', search: '?tab=containment' })).toBe('/agents/a1?tab=containment');
    expect(boundaryAddress({ pathname: '/agents/a1', search: '?tab=containment' })).not.toBe(boundaryAddress({ pathname: '/agents/a1', search: '' }));
  });

  it('leaves out the fragment, which moves within one page', () => {
    const location = { pathname: '/docs', search: '', hash: '#docs-rules' };
    expect(boundaryAddress(location)).toBe('/docs');
  });
});

describe('what the page area shows', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('draws the page while nothing has failed', () => {
    const boundary = new PageBoundary({ address: '/docs', children: 'the page' });
    expect(boundary.state).toEqual({ address: '/docs', failed: false });
    expect(boundary.render()).toBe('the page');
    const markup = renderToStaticMarkup(
      createElement(MemoryRouter, { initialEntries: ['/docs'] }, createElement(PageErrorBoundary, null, createElement('p', null, 'the page'))),
    );
    expect(markup).toBe('<p>the page</p>');
  });

  it('draws the failure in place of the page after a fault, with a button that reloads the portal', () => {
    const boundary = new PageBoundary({ address: '/docs', children: 'the page' });
    boundary.state = failed(boundary.state);
    const shown = boundary.render();
    expect(isValidElement(shown) && shown.type === PageLoadFailure).toBe(true);
    expect((shown as ReactElement<{ onReload: () => void }>).props.onReload).toBe(reloadPortal);
  });

  it('says that the page could not be loaded, why that happens and what to do', () => {
    const markup = renderToStaticMarkup(createElement(PageLoadFailure, { onReload: () => undefined }));
    expect(PAGE_LOAD_FAILED_TITLE).toBe('This page could not be loaded');
    expect(markup).toContain(`<h1 class="text-sm font-semibold text-red-700">${PAGE_LOAD_FAILED_TITLE}</h1>`);
    expect(markup).toContain(PAGE_LOAD_FAILED_BODY);
    expect(PAGE_LOAD_FAILED_BODY).toContain('The portal may have been updated since this tab was opened');
    expect(markup).toContain('role="alert"');
    expect(markup).toMatch(new RegExp(`<button type="button"[^>]*>${PAGE_RELOAD_LABEL}</button>`));
    expect(markup.match(/<button/g)).toHaveLength(1);
    expect(PAGE_RELOAD_LABEL).toBe('Reload the portal');
  });

  it('reloads when the button is pressed, and not before', () => {
    const onReload = vi.fn();
    const buttons = elementsOf(PageLoadFailure({ onReload })).filter((element) => element.type === 'button');
    expect(buttons).toHaveLength(1);
    expect(onReload).not.toHaveBeenCalled();
    (buttons[0].props.onClick as () => void)();
    expect(onReload).toHaveBeenCalledTimes(1);
  });

  it('reloads the document itself, which is what fetches the current files', () => {
    const reload = vi.fn();
    vi.stubGlobal('window', { location: { reload } });
    reloadPortal();
    expect(reload).toHaveBeenCalledTimes(1);
  });
});

describe('where the boundary stands in the application', () => {
  const open = appSrc.indexOf('<PageErrorBoundary>');
  const close = appSrc.indexOf('</PageErrorBoundary>');

  it('is one boundary, around the fallback of the pages that are fetched on demand', () => {
    expect(appSrc.match(/<PageErrorBoundary>/g)).toHaveLength(1);
    expect(open).toBeGreaterThan(-1);
    const suspense = appSrc.indexOf('<Suspense fallback={<RouteFallback />}>');
    expect(suspense).toBeGreaterThan(open);
    expect(appSrc.indexOf('</Suspense>')).toBeLessThan(close);
    // Every route is inside it, the ones that are part of the first download too.
    const routes = [...appSrc.matchAll(/<Route path=/g)].map((match) => match.index);
    expect(routes.length).toBeGreaterThan(10);
    for (const at of routes) {
      expect(at).toBeGreaterThan(open);
      expect(at).toBeLessThan(close);
    }
  });

  it('is inside the profile gate and leaves the menu and the notice above the page outside it', () => {
    expect(open).toBeGreaterThan(appSrc.indexOf('<ProfileGate>'));
    expect(close).toBeLessThan(appSrc.indexOf('</ProfileGate>'));
    // What stays on screen when a page fails: the sidebar, and the notice of what the caller is shown.
    expect(appSrc.indexOf('<Sidebar environment={config.environment} />')).toBeLessThan(open);
    expect(appSrc.indexOf('<ScopeNotice />')).toBeLessThan(open);
    expect(appSrc.indexOf('<Sidebar environment={config.environment} />')).toBeGreaterThan(-1);
  });

  it('reads the address from the router, so it is rendered inside it', () => {
    expect(appSrc.indexOf('<Router>')).toBeLessThan(appSrc.indexOf('<AuthGate config={config} />'));
    expect(appSrc).toContain("import PageErrorBoundary from './components/shared/PageBoundary';");
  });
});
