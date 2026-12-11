// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { expect, it, vi } from 'vitest';
import ReleaseEvidence from './ReleaseEvidence';
import { useAsync } from './shared/useAsync';

vi.mock('./shared/useAsync', () => ({ useAsync: vi.fn() }));
vi.mock('../contexts/UserContext', () => ({ useUser: () => ({ user: null }) }));
vi.mock('./governance/agent-tabs/EvaluationsTab', () => ({ default: ({ agentId }: { agentId: string }) => createElement('div', null, 'Selected build evidence for ' + agentId) }));

it.each([
  { loading: true, error: null },
  { loading: false, error: 'Inventory temporarily unavailable' },
  { loading: false, error: null },
])('renders the requested agent’s release tab independently of the inventory selector: %o', (state) => {
  vi.mocked(useAsync).mockReturnValue({ ...state, data: null, cause: null, reload: vi.fn() });
  const html = renderToStaticMarkup(
    createElement(MemoryRouter, { initialEntries: ['/release-evidence/current'] },
      createElement(Routes, null, createElement(Route, { path: '/release-evidence/:agentId', element: createElement(ReleaseEvidence) }))),
  );
  expect(html).toContain('Selected build evidence for current');
});
