// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { afterEach, expect, it, vi } from 'vitest';
import client, { agentsApi, ApiRequestError } from './client';
import { readAgentContexts } from './agentContexts';

const scope = { mode: 'tenants', tenants: ['ws1'] };
const first = { id: 'a', name: 'Same name', account_alias: 'one', tenant_id: 'ws1', flags: { contained: true } };
const second = { id: 'b', name: 'Same name', account_alias: 'two', tenant_id: 'ws1', flags: { contained: null } };
afterEach(() => vi.restoreAllMocks());

it('reads whole scoped context pages and preserves labels and containment without requesting each agent', async () => {
  const signal = new AbortController().signal;
  const get = vi.spyOn(client, 'get')
    .mockResolvedValueOnce({ data: { items: [first], read_scope: scope, next_after: 'a' } })
    .mockResolvedValueOnce({ data: { items: [second], read_scope: scope, next_after: null } });
  expect(await readAgentContexts(signal)).toEqual([first, second]);
  expect(get.mock.calls).toEqual([
    ['/fleet/agent-contexts', { params: { after: '' }, signal }],
    ['/fleet/agent-contexts', { params: { after: 'a' }, signal }],
  ]);
});

it('refuses to combine a changed scope or repeat a cursor', async () => {
  const get = vi.spyOn(client, 'get');
  for (const [page, message] of [
    [{ items: [second], read_scope: { mode: 'fleet', tenants: [] }, next_after: null }, 'access changed'],
    [{ items: [first], read_scope: scope, next_after: 'a' }, 'valid next page'],
  ] as const) {
    get.mockResolvedValueOnce({ data: { items: [first], read_scope: scope, next_after: 'a' } }).mockResolvedValueOnce({ data: page });
    await expect(readAgentContexts()).rejects.toThrow(message);
  }
});

it('uses the legacy list only if the first page route is absent', async () => {
  const get = vi.spyOn(client, 'get');
  const list = vi.spyOn(agentsApi, 'list').mockResolvedValue([]);
  get.mockRejectedValueOnce(new ApiRequestError('Missing', 404, 'Not Found'));
  await expect(readAgentContexts()).resolves.toEqual([]);
  for (const status of [403, 413, 503]) {
    get.mockRejectedValueOnce(new ApiRequestError('Read failed', status));
    await expect(readAgentContexts()).rejects.toMatchObject({ status });
  }
  get.mockResolvedValueOnce({ data: { items: [first], read_scope: scope, next_after: 'a' } })
    .mockRejectedValueOnce(new ApiRequestError('Missing', 404, 'Not Found'));
  await expect(readAgentContexts()).rejects.toMatchObject({ status: 404 });
  expect(list).toHaveBeenCalledTimes(1);
});
