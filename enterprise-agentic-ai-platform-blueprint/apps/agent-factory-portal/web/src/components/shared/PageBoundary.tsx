// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { Component, type ReactNode } from 'react';
import { useLocation } from 'react-router-dom';
import { CARD, Page } from './ui';

/**
 * One boundary around the pages of the portal, most of which are fetched when first opened.
 *
 * The site is published without the files of the bundle before it, so a tab that was opened
 * before an update asks for a page file that is gone. Without a boundary that failure, like
 * any fault while a page is drawn, removes the whole portal from the screen. With it the page
 * area says that the page could not be loaded and offers a reload, while the menu, the
 * profile and the notice above the page stay.
 *
 * The failure belongs to the address it happened at. When the address changes, the boundary
 * lets go and draws the page of the new address, so the menu and the browser's Back button
 * keep working without a reload.
 */
export interface PageBoundaryState {
  /** The address the boundary last drew for: the path and the query string. */
  address: string;
  /** True from a failure at that address until the address changes. */
  failed: boolean;
}

/** What a failure below the boundary changes: the page of this address is not drawn again. */
export function afterFailure(): Pick<PageBoundaryState, 'failed'> {
  return { failed: true };
}

/**
 * What a draw for an address changes. The same address changes nothing, so a failure stands
 * and a page that works keeps being drawn. Another address is a fresh start. Null: no change.
 */
export function afterAddress(address: string, state: PageBoundaryState): PageBoundaryState | null {
  return address === state.address ? null : { address, failed: false };
}

/** The address a failure belongs to. The fragment is left out: it moves within one page. */
export function boundaryAddress(location: { pathname: string; search: string }): string {
  return `${location.pathname}${location.search}`;
}

export const PAGE_LOAD_FAILED_TITLE = 'This page could not be loaded';
export const PAGE_LOAD_FAILED_BODY =
  'A file of the page could not be fetched, or the page failed while it was drawn. The portal may have been updated since this tab was opened: reload it to get the current version.';
export const PAGE_RELOAD_LABEL = 'Reload the portal';

const RELOAD_BTN = 'mt-4 px-3.5 py-1.5 rounded-lg bg-blue-700 text-white text-sm font-medium hover:bg-blue-800';

/** What the page area shows in place of a page that failed. */
export function PageLoadFailure({ onReload }: { onReload: () => void }) {
  return (
    <Page>
      <div className={`${CARD} border-red-200/70 p-6 max-w-2xl`} role="alert">
        <h1 className="text-sm font-semibold text-red-700">{PAGE_LOAD_FAILED_TITLE}</h1>
        <p className="text-sm text-slate-600 mt-1">{PAGE_LOAD_FAILED_BODY}</p>
        <button type="button" className={RELOAD_BTN} onClick={onReload}>
          {PAGE_RELOAD_LABEL}
        </button>
      </div>
    </Page>
  );
}

/** Loads the portal again from the server, which is what brings the current files. */
export function reloadPortal(): void {
  window.location.reload();
}

interface BoundaryProps {
  address: string;
  children: ReactNode;
}

/** The boundary itself. An error boundary has to be a class: only a class can catch a fault below it. */
export class PageBoundary extends Component<BoundaryProps, PageBoundaryState> {
  state: PageBoundaryState = { address: this.props.address, failed: false };

  static getDerivedStateFromError(): Pick<PageBoundaryState, 'failed'> {
    return afterFailure();
  }

  static getDerivedStateFromProps(props: BoundaryProps, state: PageBoundaryState): PageBoundaryState | null {
    return afterAddress(props.address, state);
  }

  render(): ReactNode {
    return this.state.failed ? <PageLoadFailure onReload={reloadPortal} /> : this.props.children;
  }
}

/** The boundary for the address the router is at. Rendered inside the router. */
export default function PageErrorBoundary({ children }: { children: ReactNode }) {
  return <PageBoundary address={boundaryAddress(useLocation())}>{children}</PageBoundary>;
}
