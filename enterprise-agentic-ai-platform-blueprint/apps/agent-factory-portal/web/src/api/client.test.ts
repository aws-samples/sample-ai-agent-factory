// SPDX-License-Identifier: Apache-2.0
// Derived from Agentic Governance Platform (Apache-2.0); modified for the Agent Factory Portal.
import { AxiosError, type AxiosAdapter, type InternalAxiosRequestConfig } from 'axios';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import client, {
  API_UNREACHABLE_MESSAGE,
  ApiRequestError,
  MAX_ERROR_BODY_BYTES,
  ROUTE_NOT_FOUND_DETAIL,
  agentMcpGrantsApi,
  agentOpsApi,
  agentsApi,
  catalogApi,
  configureApiClient,
  costApi,
  errorBodyOf,
  fleetApi,
  formatApiErrorDetail,
  governanceGraphApi,
  guardrailsApi,
  isNotFound,
  isRouteNotServed,
  mcpServersApi,
  observabilityApi,
  userApi,
} from './client';
import clientSrc from './client.ts?raw';
import { AUTH_401_RELOAD_MESSAGE } from './authRetry';
import { FIREWALL_BLOCKED_MESSAGE, GATEWAY_FORBIDDEN_MESSAGE, TOO_MANY_REQUESTS_MESSAGE } from './gatewayErrors';
import { CALLER_HEADER } from '../auth/callerSubject';
import { registerTokenSource } from '../auth/tokenBroker';

describe('formatApiErrorDetail', () => {
  it('passes a plain string detail through unchanged', () => {
    expect(formatApiErrorDetail('Agent not found', 'fallback')).toBe('Agent not found');
  });

  it('falls back to the given message when detail is missing or empty', () => {
    expect(formatApiErrorDetail(undefined, 'network error')).toBe('network error');
    expect(formatApiErrorDetail('', 'network error')).toBe('network error');
    expect(formatApiErrorDetail([], 'network error')).toBe('network error');
  });

  it('joins a validation-error list into field: message text', () => {
    const detail = [
      { loc: ['query', 'date_from'], msg: 'invalid date' },
      { loc: ['query', 'limit'], msg: 'must be positive' },
    ];
    expect(formatApiErrorDetail(detail, 'fallback')).toBe('date_from: invalid date; limit: must be positive');
  });

  it('uses the bare message when loc has no field segment', () => {
    expect(formatApiErrorDetail([{ loc: ['body'], msg: 'malformed request' }], 'fallback')).toBe('malformed request');
  });
});

describe('the endpoints the portal calls', () => {
  afterEach(() => vi.restoreAllMocks());

  it('calls exactly the documented GET paths, relative to the API base', async () => {
    const get = vi.spyOn(client, 'get').mockResolvedValue({ data: {} });
    await userApi.getCurrentUser();
    await agentsApi.list({ lifecycle_state: 'approved' });
    await agentsApi.get('a 1');
    await agentOpsApi.runtime('a1', { stage: 'prod' });
    await agentOpsApi.deployments('a1', { limit: 25 });
    await agentOpsApi.evalRuns('a1');
    await agentMcpGrantsApi.list('a1');
    await observabilityApi.getAgentTraces('a1', { page: 2, limit: 20 });
    await observabilityApi.getAgentMetrics('a1', { dateFrom: '2026-01-01', dateTo: '2026-01-31' });
    await mcpServersApi.list();
    await mcpServersApi.get('m1');
    await mcpServersApi.policies('m1');
    await mcpServersApi.policyEnforcement('m1');
    await mcpServersApi.connectedAgents('m1');
    await governanceGraphApi.get();
    await governanceGraphApi.principal('p/1', 'group');
    await observabilityApi.getSettings();
    await observabilityApi.getMetrics('tenant', { dateFrom: '2026-01-01', dateTo: '2026-01-31' });
    await guardrailsApi.list();
    await guardrailsApi.get('g1');
    await fleetApi.health();
    await catalogApi.models();
    await catalogApi.tools();

    expect(get.mock.calls.map((c) => c[0])).toEqual([
      '/users/me',
      '/agents',
      '/agents/a%201',
      '/agents/a1/runtime',
      '/agents/a1/deployments',
      '/agents/a1/evals/runs',
      '/agents/a1/mcp-grants',
      '/agents/a1/traces',
      '/agents/a1/metrics',
      '/mcp-servers',
      '/mcp-servers/m1',
      '/mcp-servers/m1/policies',
      '/mcp-servers/m1/policy-enforcement',
      '/mcp-servers/m1/grants',
      '/governance-graph',
      '/principals/p%2F1',
      '/observability/settings',
      '/observability/metrics',
      '/guardrails',
      '/guardrails/g1',
      '/fleet/health',
      '/catalog/models',
      '/catalog/tools',
    ]);
  });

  it('calls the developer experience and policy reads at their documented paths, with GET only', async () => {
    const get = vi.spyOn(client, 'get').mockResolvedValue({ data: {} });
    const writes = (['post', 'put', 'patch', 'delete'] as const).map((method) => vi.spyOn(client, method));
    await catalogApi.goldenPaths();
    await userApi.myAgents();
    await agentsApi.toolAccess('a 1');
    await mcpServersApi.promotionCheck('m/1', 7);
    expect(get.mock.calls.map((c) => c[0])).toEqual([
      '/catalog/golden-paths',
      '/me/agents',
      '/agents/a%201/tool-access',
      '/mcp-servers/m%2F1/promotion-check',
    ]);
    // Only the promotion check takes a parameter: the window in days.
    expect(get.mock.calls.map((c) => (c[1] as { params?: unknown } | undefined)?.params)).toEqual([undefined, undefined, undefined, { days: 7 }]);
    for (const write of writes) expect(write).not.toHaveBeenCalled();
  });

  it('calls the posture, data access and shared-account reads at their documented paths, with GET only and no parameter', async () => {
    const get = vi.spyOn(client, 'get').mockResolvedValue({ data: {} });
    const writes = (['post', 'put', 'patch', 'delete'] as const).map((method) => vi.spyOn(client, method));
    await agentsApi.posture('a 1');
    await agentsApi.dataAccess('a/1');
    await fleetApi.posture();
    await fleetApi.sharedAccounts();
    expect(get.mock.calls.map((c) => c[0])).toEqual([
      '/agents/a%201/posture',
      '/agents/a%2F1/data-access',
      '/fleet/posture',
      '/fleet/shared-accounts',
    ]);
    expect(get.mock.calls.map((c) => c[1])).toEqual([undefined, undefined, undefined, undefined]);
    for (const write of writes) expect(write).not.toHaveBeenCalled();
  });

  it('calls the two billed cost reads at their documented paths, with GET only and no parameter', async () => {
    const get = vi.spyOn(client, 'get').mockResolvedValue({ data: {} });
    const writes = (['post', 'put', 'patch', 'delete'] as const).map((method) => vi.spyOn(client, method));
    await costApi.summary();
    await costApi.agent('a/1 b');
    expect(get.mock.calls.map((c) => c[0])).toEqual(['/cost/summary', '/cost/agents/a%2F1%20b']);
    // Neither takes a parameter: the API serves its snapshot, and no request can ask it for another period.
    expect(get.mock.calls.map((c) => c[1])).toEqual([undefined, undefined]);
    for (const write of writes) expect(write).not.toHaveBeenCalled();
  });

  it('sends the documented query parameters', async () => {
    const get = vi.spyOn(client, 'get').mockResolvedValue({ data: {} });
    await agentsApi.list({ lifecycle_state: 'approved' });
    await agentOpsApi.runtime('a1', { stage: 'prod' });
    await agentOpsApi.deployments('a1', { stage: 'prod', limit: 25 });
    await observabilityApi.getAgentTraces('a1', { page: 2, limit: 20 });
    await observabilityApi.getAgentMetrics('a1', { dateFrom: '2026-01-01', dateTo: '2026-01-31' });
    await observabilityApi.getMetrics('platform', { dateFrom: '2026-01-01', dateTo: '2026-01-31' });
    await governanceGraphApi.principal('p1', 'user');
    expect(get.mock.calls.map((c) => (c[1] as { params?: unknown } | undefined)?.params)).toEqual([
      { lifecycle_state: 'approved' },
      { stage: 'prod' },
      { stage: 'prod', limit: 25 },
      { page: 2, limit: 20 },
      { date_from: '2026-01-01', date_to: '2026-01-31' },
      { scope: 'platform', date_from: '2026-01-01', date_to: '2026-01-31' },
      { kind: 'user' },
    ]);
  });
});

describe('request and 401 handling', () => {
  const originalAdapter = client.defaults.adapter;
  let seen: InternalAxiosRequestConfig[];
  // Recorded at call time: a retry reuses and mutates the same request config object.
  let authHeaders: unknown[];

  function respondWith(statuses: number[], body: unknown = { detail: 'Agent not found' }) {
    const queue = [...statuses];
    const adapter: AxiosAdapter = async (config) => {
      seen.push(config);
      authHeaders.push(config.headers.Authorization);
      const status = queue.shift() ?? 200;
      const response = { data: status === 200 ? { ok: true } : body, status, statusText: '', headers: {}, config };
      if (status >= 200 && status < 300) return response;
      throw new AxiosError(`Request failed with status code ${status}`, 'ERR_BAD_REQUEST', config, null, response);
    };
    client.defaults.adapter = adapter;
  }

  beforeEach(() => {
    seen = [];
    authHeaders = [];
    configureApiClient('https://api.example.com/api/v1');
  });
  afterEach(() => {
    client.defaults.adapter = originalAdapter;
    registerTokenSource(null);
  });

  it('uses the configured base URL and the bearer token from the token broker', async () => {
    registerTokenSource({ getToken: async () => 'cached-token' });
    respondWith([200]);
    await agentsApi.list();
    expect(seen).toHaveLength(1);
    expect(seen[0].baseURL).toBe('https://api.example.com/api/v1');
    expect(seen[0].url).toBe('/agents');
    expect(seen[0].method).toBe('get');
    expect(seen[0].headers.Authorization).toBe('Bearer cached-token');
  });

  it('sends no Authorization header and no identity header when there is no session', async () => {
    respondWith([200]);
    await agentsApi.list();
    expect(seen[0].headers.Authorization).toBeUndefined();
    expect(Object.keys(seen[0].headers).map((h) => h.toLowerCase())).not.toContain('x-user-email');
  });

  it('retries a 401 once with a force-refreshed token', async () => {
    const getToken = vi.fn(async (opts?: { forceRefresh?: boolean }) => (opts?.forceRefresh ? 'fresh-token' : 'stale-token'));
    registerTokenSource({ getToken });
    respondWith([401, 200]);
    await expect(agentsApi.list()).resolves.toEqual({ ok: true });
    expect(authHeaders).toEqual(['Bearer stale-token', 'Bearer fresh-token']);
    expect(getToken).toHaveBeenCalledWith({ forceRefresh: true });
  });

  it('does not retry a second time when the refreshed token is also refused', async () => {
    registerTokenSource({ getToken: async (opts) => (opts?.forceRefresh ? 'fresh-token' : 'stale-token') });
    respondWith([401, 401, 200]);
    const failure = await agentsApi.list().catch((e: unknown) => e);
    expect(authHeaders).toEqual(['Bearer stale-token', 'Bearer fresh-token']);
    expect(failure).toBeInstanceOf(ApiRequestError);
    expect((failure as ApiRequestError).status).toBe(401);
    expect((failure as ApiRequestError).message).toBe(AUTH_401_RELOAD_MESSAGE);
  });

  it('reports a read an older API does not serve as not found, so a page can hide the feature', async () => {
    // What an API without the route answers.
    respondWith([404, 404, 404, 404], { detail: 'Not Found' });
    for (const read of [() => catalogApi.goldenPaths(), () => userApi.myAgents(), () => agentsApi.toolAccess('a1'), () => mcpServersApi.promotionCheck('m1', 7)]) {
      const failure = await read().catch((e: unknown) => e);
      expect(isNotFound(failure)).toBe(true);
    }
    expect(seen.map((config) => config.method)).toEqual(['get', 'get', 'get', 'get']);
    // The twin: a failure that is not a 404 is not taken for a missing feature.
    respondWith([500], { detail: 'The golden-path catalog is invalid.' });
    const broken = await catalogApi.goldenPaths().catch((e: unknown) => e);
    expect(isNotFound(broken)).toBe(false);
    expect((broken as ApiRequestError).message).toBe('The golden-path catalog is invalid.');
  });

  it('reports the posture, data access and shared-account reads an older API does not serve as not found', async () => {
    respondWith([404, 404, 404, 404], { detail: 'Not Found' });
    for (const read of [() => agentsApi.posture('a1'), () => agentsApi.dataAccess('a1'), () => fleetApi.posture(), () => fleetApi.sharedAccounts()]) {
      const failure = await read().catch((e: unknown) => e);
      expect(isNotFound(failure)).toBe(true);
    }
    expect(seen.map((config) => config.method)).toEqual(['get', 'get', 'get', 'get']);
    // The twins: a refusal and an outage are failures, never a missing feature. Neither is retried.
    respondWith([403], { detail: 'The shared accounts are shown to the platform, security and SRE roles.' });
    const refused = await fleetApi.sharedAccounts().catch((e: unknown) => e);
    expect(isNotFound(refused)).toBe(false);
    expect((refused as ApiRequestError).status).toBe(403);
    expect((refused as ApiRequestError).message).toBe('The shared accounts are shown to the platform, security and SRE roles.');
    respondWith([503], { detail: 'The caller could not be verified.' });
    const down = await agentsApi.posture('a1').catch((e: unknown) => e);
    expect(isNotFound(down)).toBe(false);
    expect((down as ApiRequestError).status).toBe(503);
    expect(seen).toHaveLength(6);
  });

  it('tells a 404 for a route the API does not serve from a 404 about the agent that was asked for', async () => {
    const reads = [() => agentsApi.posture('a1'), () => agentsApi.dataAccess('a1'), () => agentsApi.toolAccess('a1')];
    // What an API without the route answers: the framework's own words.
    respondWith([404, 404, 404], { detail: 'Not Found' });
    for (const read of reads) {
      const failure = await read().catch((e: unknown) => e);
      expect(isRouteNotServed(failure)).toBe(true);
    }
    // What this API answers for an agent the caller is not shown, or is no longer shown.
    for (const sentence of ['Agent not found', 'This agent is not shown for now: the account its Runtime runs in could not be read.']) {
      respondWith([404, 404, 404], { detail: sentence });
      for (const read of reads) {
        const failure = await read().catch((e: unknown) => e);
        expect(isNotFound(failure)).toBe(true);
        expect(isRouteNotServed(failure)).toBe(false);
        // The view shows the API's sentence, which is the error's message.
        expect((failure as ApiRequestError).message).toBe(sentence);
      }
    }
    expect(ROUTE_NOT_FOUND_DETAIL).toBe('Not Found');
  });

  it('tells the two 404s of the promotion check apart the same way: the route, and the gateway that was asked for', async () => {
    respondWith([404], { detail: 'Not Found' });
    expect(isRouteNotServed(await mcpServersApi.promotionCheck('m1', 7).catch((e: unknown) => e))).toBe(true);
    // What this API answers for a gateway that is not in the caller's inventory, or no longer is.
    respondWith([404], { detail: 'MCP server not found' });
    const gone = await mcpServersApi.promotionCheck('m1', 7).catch((e: unknown) => e);
    expect(isNotFound(gone)).toBe(true);
    expect(isRouteNotServed(gone)).toBe(false);
    expect((gone as ApiRequestError).message).toBe('MCP server not found');
  });

  it('takes a 404 that carries no sentence of the API for a route that is not served', async () => {
    // A gateway or a proxy in front of the API answers a path it has no route for in its own body.
    for (const body of [{ message: 'Not Found' }, {}, null, '', '<html>Not Found</html>', { detail: '' }, { detail: '  ' }, { detail: ' Not Found ' }]) {
      respondWith([404], body);
      expect(isRouteNotServed(await agentsApi.posture('a1').catch((e: unknown) => e))).toBe(true);
    }
  });

  it('never takes another failure, or no failure, for a route that is not served', async () => {
    for (const [status, detail] of [[403, 'Not Found'], [500, 'Not Found'], [503, 'Agent not found'], [400, 'Not Found']] as const) {
      respondWith([status], { detail });
      expect(isRouteNotServed(await agentsApi.posture('a1').catch((e: unknown) => e))).toBe(false);
    }
    for (const other of [null, undefined, new Error('Not Found'), { status: 404, detail: 'Not Found' }, 'Not Found']) {
      expect(isRouteNotServed(other)).toBe(false);
    }
    expect(isRouteNotServed(new ApiRequestError('Not Found', 404, 'Not Found'))).toBe(true);
    expect(isRouteNotServed(new ApiRequestError('Agent not found', 404, 'Agent not found'))).toBe(false);
  });

  it('reports other failures with the API detail and the status', async () => {
    respondWith([404]);
    const failure = await agentsApi.get('missing').catch((e: unknown) => e);
    expect(failure).toBeInstanceOf(ApiRequestError);
    expect((failure as ApiRequestError).message).toBe('Agent not found');
    expect(isNotFound(failure)).toBe(true);
    respondWith([500], { detail: 'boom' });
    expect(isNotFound(await agentsApi.list().catch((e: unknown) => e))).toBe(false);
  });

  it.each([
    ['the transport reports a network error', () => new AxiosError('Network Error', 'ERR_NETWORK')],
    ['the request was aborted', () => new AxiosError('Request aborted', 'ECONNABORTED')],
    ['something that is not a response was thrown', () => new Error('socket hang up')],
  ])('says that the API could not be reached when %s, in the portal’s words', async (_name, thrown) => {
    expect(API_UNREACHABLE_MESSAGE).toBe('The portal API could not be reached.');
    client.defaults.adapter = async () => {
      throw thrown();
    };
    for (const call of [() => agentsApi.list(), () => userApi.getCurrentUser(), () => agentsApi.evidence('a1')]) {
      const failure = (await call().catch((e: unknown) => e)) as ApiRequestError;
      expect(failure).toBeInstanceOf(ApiRequestError);
      expect(failure.message).toBe(API_UNREACHABLE_MESSAGE);
      // No status: the profile read is repeated quietly for exactly this.
      expect(failure.status).toBeUndefined();
      expect(failure.detail).toBeUndefined();
    }
  });

  it('keeps the status sentence for an answer that has a status and no detail, the twin of no answer', async () => {
    respondWith([502], '<html><body>Bad Gateway</body></html>');
    const failure = (await agentsApi.list().catch((e: unknown) => e)) as ApiRequestError;
    expect(failure.message).toBe('Request failed with status code 502');
    expect(failure.status).toBe(502);
    // And an answer with a detail keeps its own sentence.
    respondWith([503], { detail: 'The caller could not be verified.' });
    expect(((await agentsApi.list().catch((e: unknown) => e)) as ApiRequestError).message).toBe('The caller could not be verified.');
  });
});

describe('errorBodyOf', () => {
  const json = (value: unknown) => new Blob([JSON.stringify(value)], { type: 'application/json' });

  it('returns a body that is not a Blob as it is', async () => {
    const body = { detail: 'Agent not found' };
    expect(await errorBodyOf(body)).toBe(body);
    expect(await errorBodyOf(undefined)).toBeUndefined();
    expect(await errorBodyOf('plain text')).toBe('plain text');
  });

  it('parses a JSON Blob, whatever content type it was given', async () => {
    expect(await errorBodyOf(json({ detail: 'The caller could not be verified.' }))).toEqual({
      detail: 'The caller could not be verified.',
    });
    expect(await errorBodyOf(new Blob(['{"detail":"x"}']))).toEqual({ detail: 'x' });
  });

  it('gives undefined for a Blob that is empty or not JSON', async () => {
    expect(await errorBodyOf(new Blob([]))).toBeUndefined();
    expect(await errorBodyOf(new Blob(['<html><body>504 Gateway Timeout</body></html>'], { type: 'text/html' }))).toBeUndefined();
  });

  it('reads a Blob up to the size limit and not beyond it', async () => {
    const wrap = (length: number) => `{"detail":"${'a'.repeat(length - 13)}"}`;
    const atLimit = new Blob([wrap(MAX_ERROR_BODY_BYTES)]);
    const over = new Blob([wrap(MAX_ERROR_BODY_BYTES + 1)]);
    expect(atLimit.size).toBe(MAX_ERROR_BODY_BYTES);
    expect(over.size).toBe(MAX_ERROR_BODY_BYTES + 1);
    expect(((await errorBodyOf(atLimit)) as { detail: string }).detail).toHaveLength(MAX_ERROR_BODY_BYTES - 13);
    expect(await errorBodyOf(over)).toBeUndefined();
  });
});

describe('a failed download', () => {
  const originalAdapter = client.defaults.adapter;
  const SENTENCE = 'The caller could not be verified, so nothing was read. Try again shortly.';
  let seen: InternalAxiosRequestConfig[];
  let authHeaders: unknown[];

  /** Answers each request in turn; a body is what a browser hands over for `responseType: 'blob'`. */
  function respondWith(answers: { status: number; data: unknown; headers?: Record<string, string> }[]) {
    const queue = [...answers];
    const adapter: AxiosAdapter = async (config) => {
      seen.push(config);
      authHeaders.push(config.headers.Authorization);
      const answer = queue.shift();
      if (!answer) throw new Error('no answer left');
      const response = { data: answer.data, status: answer.status, statusText: '', headers: answer.headers ?? {}, config };
      if (answer.status >= 200 && answer.status < 300) return response;
      throw new AxiosError(`Request failed with status code ${answer.status}`, 'ERR_BAD_RESPONSE', config, null, response);
    };
    client.defaults.adapter = adapter;
  }
  const jsonBlob = (value: unknown) => new Blob([JSON.stringify(value)], { type: 'application/json' });
  const downloads: [string, () => Promise<unknown>][] = [
    ['the evidence document', () => agentsApi.evidence('a1')],
    ['the inventory export', () => agentsApi.exportInventory('csv')],
  ];

  beforeEach(() => {
    seen = [];
    authHeaders = [];
    configureApiClient('https://api.example.com/api/v1');
  });
  afterEach(() => {
    client.defaults.adapter = originalAdapter;
    registerTokenSource(null);
  });

  it.each(downloads)('reports the sentence of the API for %s', async (_name, download) => {
    respondWith([{ status: 503, data: jsonBlob({ detail: SENTENCE }) }]);
    const failure = (await download().catch((e: unknown) => e)) as ApiRequestError;
    expect(seen[0].responseType).toBe('blob');
    expect(failure).toBeInstanceOf(ApiRequestError);
    expect(failure.message).toBe(SENTENCE);
    expect(failure.status).toBe(503);
    expect(failure.detail).toBe(SENTENCE);
    expect(failure.body).toEqual({ detail: SENTENCE });
  });

  it.each(downloads)('returns the file untouched when %s succeeds', async (_name, download) => {
    // A file that happens to be JSON with a `detail` is still a file.
    const file = jsonBlob({ detail: 'part of the document' });
    respondWith([{ status: 200, data: file, headers: { 'content-disposition': 'attachment; filename="x.json"' } }]);
    const saved = (await download()) as { blob: Blob; contentDisposition: string | null; readScope: string | null };
    expect(saved.blob).toBe(file);
    expect(saved.contentDisposition).toBe('attachment; filename="x.json"');
    // An API that does not scope reads sends no scope header.
    expect(saved.readScope).toBeNull();
  });

  it.each(downloads)('hands over the read scope header of %s', async (_name, download) => {
    const file = jsonBlob([]);
    respondWith([{ status: 200, data: file, headers: { 'x-portal-read-scope': 'tenants' } }]);
    const scoped = (await download()) as { contentDisposition: string | null; readScope: string | null };
    expect(scoped.readScope).toBe('tenants');
    expect(scoped.contentDisposition).toBeNull();

    respondWith([{ status: 200, data: file, headers: { 'x-portal-read-scope': 'fleet' } }]);
    expect(((await download()) as { readScope: string | null }).readScope).toBe('fleet');
  });

  it('reports a 404 as not found and joins a validation list, as for any other read', async () => {
    respondWith([{ status: 404, data: jsonBlob({ detail: 'Agent not found' }) }]);
    const missing = await agentsApi.evidence('nope').catch((e: unknown) => e);
    expect(isNotFound(missing)).toBe(true);
    expect((missing as ApiRequestError).message).toBe('Agent not found');

    respondWith([{ status: 422, data: jsonBlob({ detail: [{ loc: ['query', 'format'], msg: 'must be csv or json' }] }) }]);
    const invalid = (await agentsApi.exportInventory('csv').catch((e: unknown) => e)) as ApiRequestError;
    expect(invalid.message).toBe('format: must be csv or json');
    expect(invalid.status).toBe(422);
  });

  it.each([
    ['an HTML page', () => new Blob(['<html><body>504 Gateway Timeout</body></html>'], { type: 'text/html' })],
    ['an empty body', () => new Blob([])],
    ['a body over the size limit', () => new Blob([`{"detail":"${'a'.repeat(MAX_ERROR_BODY_BYTES)}"}`])],
    ['JSON without a detail', () => jsonBlob({ message: 'Too Many Requests' })],
  ])('keeps the status sentence for %s', async (_name, body) => {
    respondWith([{ status: 504, data: body() }]);
    const failure = (await agentsApi.evidence('a1').catch((e: unknown) => e)) as ApiRequestError;
    expect(failure).toBeInstanceOf(ApiRequestError);
    expect(failure.message).toBe('Request failed with status code 504');
    expect(failure.status).toBe(504);
    expect(failure.detail).toBeUndefined();
  });

  it('still retries a 401 once with a fresh token, and then saves the file', async () => {
    registerTokenSource({ getToken: async (opts) => (opts?.forceRefresh ? 'fresh-token' : 'stale-token') });
    const file = new Blob(['{}']);
    respondWith([
      { status: 401, data: jsonBlob({ detail: 'Token expired' }) },
      { status: 200, data: file },
    ]);
    const saved = await agentsApi.evidence('a1');
    expect(saved.blob).toBe(file);
    expect(authHeaders).toEqual(['Bearer stale-token', 'Bearer fresh-token']);
  });

  it('reports a 401 that survives the retry with the sign-in sentence, not the body', async () => {
    registerTokenSource({ getToken: async (opts) => (opts?.forceRefresh ? 'fresh-token' : 'stale-token') });
    respondWith([
      { status: 401, data: jsonBlob({ detail: 'Token expired' }) },
      { status: 401, data: jsonBlob({ detail: 'Token expired' }) },
    ]);
    const failure = (await agentsApi.exportInventory('csv').catch((e: unknown) => e)) as ApiRequestError;
    expect(authHeaders).toEqual(['Bearer stale-token', 'Bearer fresh-token']);
    expect(failure.status).toBe(401);
    expect(failure.message).toBe(AUTH_401_RELOAD_MESSAGE);
  });

  it('leaves a read that asked for JSON as it was', async () => {
    respondWith([{ status: 503, data: { detail: SENTENCE } }]);
    const failure = (await agentsApi.list().catch((e: unknown) => e)) as ApiRequestError;
    expect(failure.message).toBe(SENTENCE);
    expect(failure.body).toEqual({ detail: SENTENCE });
    // No response at all: the portal's own sentence, no status.
    client.defaults.adapter = async (config) => {
      throw new AxiosError('Network Error', 'ERR_NETWORK', config);
    };
    const offline = (await agentsApi.evidence('a1').catch((e: unknown) => e)) as ApiRequestError;
    expect(offline.message).toBe(API_UNREACHABLE_MESSAGE);
    expect(offline.status).toBeUndefined();
  });
});

describe('the caller key and refusals in front of the API', () => {
  const originalAdapter = client.defaults.adapter;
  const PAGE = 'https://portal.example.com';
  // Made-up keys in the form the API issues: 43 characters of the base64url alphabet.
  const KEY_1 = `${'Ab3-_'.repeat(8)}one`;
  const KEY_2 = `${'Cd4_-'.repeat(8)}two`;
  const KEY_3 = `${'Ef5-_'.repeat(8)}six`;

  const b64url = (text: string): string =>
    btoa(text).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
  const tokenWith = (payload: unknown): string => `${b64url('{"alg":"RS256"}')}.${b64url(JSON.stringify(payload))}.sig`;
  const SUBJECT = '3f2a1b4c-5d6e-4f70-8a9b-0c1d2e3f4a5b';
  const OBJECT_ID = '9e8d7c6b-5a49-4382-9716-05f4e3d2c1b0';
  const STALE = tokenWith({ sub: SUBJECT, oid: OBJECT_ID, email: 'a@example.com', n: 1 });
  const FRESH = tokenWith({ sub: SUBJECT, oid: OBJECT_ID, email: 'a@example.com', n: 2 });

  interface Sent {
    method: string | undefined;
    url: string | undefined;
    authorization: unknown;
    caller: unknown;
    data: unknown;
  }
  type Answer = { status: number; data?: unknown };
  let seen: InternalAxiosRequestConfig[];
  // Recorded at call time: a repeat reuses the headers of the request it repeats.
  let sent: Sent[];

  /** Answers every request with what `route` gives for it. A 200 without data answers `{ ok: true }`. */
  function serve(route: (request: Sent, config: InternalAxiosRequestConfig) => Answer | Promise<Answer>) {
    const adapter: AxiosAdapter = async (config) => {
      const request: Sent = {
        method: config.method,
        url: config.url,
        authorization: config.headers.get('Authorization'),
        caller: config.headers.get(CALLER_HEADER),
        data: config.data,
      };
      seen.push(config);
      sent.push(request);
      const answer = await route(request, config);
      const data = answer.status === 200 ? (answer.data ?? { ok: true }) : answer.data;
      const response = { data, status: answer.status, statusText: '', headers: {}, config };
      if (answer.status >= 200 && answer.status < 300) return response;
      throw new AxiosError(`Request failed with status code ${answer.status}`, 'ERR_BAD_REQUEST', config, null, response);
    };
    client.defaults.adapter = adapter;
  }

  const PROFILE = { email: 'a@example.com', role: 'viewer', role_level: 0, can_deploy: false, oid: null, name: null, tenants: [] };
  const FORBIDDEN = { message: 'Forbidden' };
  const UNAUTHORIZED = { message: 'Unauthorized' };

  /**
   * The API behind its gateway, as far as the caller key goes: the profile route needs no key
   * and hands out `issue`; every other route answers 401 without a key, 403 with one that is
   * not in `accept`, and 200 otherwise. A request that asked for a file gets its body as one.
   */
  function gateway(state: { issue: unknown; accept: string[] }) {
    return (request: Sent, config: InternalAxiosRequestConfig): Answer => {
      const body = (value: unknown) => (config.responseType === 'blob' ? new Blob([JSON.stringify(value)]) : value);
      if (request.url === '/users/me') return { status: 200, data: { ...PROFILE, caller_key: state.issue } };
      if (typeof request.authorization !== 'string' || typeof request.caller !== 'string') return { status: 401, data: body(UNAUTHORIZED) };
      if (!state.accept.includes(request.caller)) return { status: 403, data: body(FORBIDDEN) };
      return { status: 200, data: config.responseType === 'blob' ? new Blob(['{}']) : undefined };
    };
  }
  const failureOf = async (call: () => Promise<unknown>) => (await call().catch((e: unknown) => e)) as ApiRequestError;
  const profileReads = () => sent.filter((s) => s.url === '/users/me');
  const others = () => sent.filter((s) => s.url !== '/users/me');

  beforeEach(() => {
    seen = [];
    sent = [];
    configureApiClient('/api/v1');
    registerTokenSource({ getToken: async () => STALE });
  });
  afterEach(() => {
    client.defaults.adapter = originalAdapter;
    registerTokenSource(null);
    configureApiClient('/api/v1');
    vi.unstubAllGlobals();
  });

  describe('where the key comes from and where it goes', () => {
    it('sends no caller header on the profile read, and the key of its answer on every other request', async () => {
      serve(gateway({ issue: KEY_1, accept: [KEY_1] }));
      await userApi.getCurrentUser();
      await agentsApi.list();
      await client.post('/registrations', { name: 'x' });
      await agentsApi.evidence('a1');
      expect(seen[0].baseURL).toBe('/api/v1');
      expect(sent.map((s) => [s.method, s.url, s.caller])).toEqual([
        ['get', '/users/me', undefined],
        ['get', '/agents', KEY_1],
        ['post', '/registrations', KEY_1],
        ['get', '/agents/a1/evidence', KEY_1],
      ]);
      expect(sent.every((s) => s.authorization === `Bearer ${STALE}`)).toBe(true);
    });

    it('sends no caller header on a later profile read either, when it already holds a key', async () => {
      serve(gateway({ issue: KEY_1, accept: [KEY_1] }));
      await userApi.getCurrentUser();
      await userApi.getCurrentUser();
      await client.get('/users/me', { params: { t: 1 } });
      expect(profileReads()).toHaveLength(3);
      expect(profileReads().map((s) => s.caller)).toEqual([undefined, undefined, undefined]);
      // The twin: the next request of another route still carries the key.
      await agentsApi.list();
      expect(sent[3].caller).toBe(KEY_1);
    });

    it('puts nothing of the token in a header but the token itself: no subject, no object id, no email', async () => {
      serve(gateway({ issue: KEY_1, accept: [KEY_1] }));
      await userApi.getCurrentUser();
      await agentsApi.list();
      await client.post('/registrations', { name: 'x' });
      for (const config of seen) {
        const headers = config.headers.toJSON() as Record<string, unknown>;
        for (const [name, value] of Object.entries(headers)) {
          expect(['accept', 'authorization', 'content-type', 'x-portal-caller']).toContain(name.toLowerCase());
          if (name.toLowerCase() === 'authorization') continue;
          for (const claim of [SUBJECT, OBJECT_ID, 'a@example.com']) expect(String(value)).not.toContain(claim);
        }
      }
      // The header is the key as the API sent it, and nothing else.
      expect(others().map((s) => s.caller)).toEqual([KEY_1, KEY_1]);
    });

    it('sends the key with a token it cannot read: the key does not come from the token', async () => {
      registerTokenSource({ getToken: async () => 'opaque-token' });
      serve(gateway({ issue: KEY_1, accept: [KEY_1] }));
      await userApi.getCurrentUser();
      await expect(agentsApi.list()).resolves.toEqual({ ok: true });
      expect(sent[1]).toMatchObject({ authorization: 'Bearer opaque-token', caller: KEY_1 });
    });

    it('hands the pages the profile without the key', async () => {
      serve(gateway({ issue: KEY_1, accept: [KEY_1] }));
      const profile = await userApi.getCurrentUser();
      expect(profile).toEqual(PROFILE);
      expect(Object.keys(profile)).not.toContain('caller_key');
      expect(JSON.stringify(profile)).not.toContain(KEY_1);
    });

    it('keeps the key in memory only: nothing is written to storage', async () => {
      const writes: [string, string][] = [];
      const storage = () => ({
        getItem: () => null,
        setItem: (key: string, value: string) => void writes.push([key, value]),
        removeItem: () => undefined,
      });
      vi.stubGlobal('sessionStorage', storage());
      vi.stubGlobal('localStorage', storage());
      serve(gateway({ issue: KEY_1, accept: [KEY_1] }));
      await userApi.getCurrentUser();
      await agentsApi.list();
      expect(sent[1].caller).toBe(KEY_1);
      expect(writes).toEqual([]);
      // The one thing the client ever stores is the count of reloads after a 401.
      expect(clientSrc.match(/safeStorage\.write\(/g)).toHaveLength(1);
      expect(clientSrc).toContain('safeStorage.write(AUTH_401_COUNT_KEY, String(countAfter401(latched401, attempts)));');
      expect(clientSrc).not.toMatch(/localStorage|sessionStorage|document\.cookie/);
    });

    it('forgets the key when the client is pointed at an API again', async () => {
      serve(gateway({ issue: KEY_1, accept: [KEY_1] }));
      await userApi.getCurrentUser();
      configureApiClient('/api/v1');
      serve(() => ({ status: 200 }));
      await agentsApi.list();
      expect(sent[1].caller).toBeUndefined();
    });
  });

  describe('an API that hands out no key', () => {
    it.each([
      ['an older API, whose profile has no such field', PROFILE],
      ['an API reached without its gateway, which sends null', { ...PROFILE, caller_key: null }],
      ['an answer that is not a profile at all', '<html></html>'],
    ])('sends no caller header to %s, and every request works as before', async (_name, profile) => {
      serve((request) => (request.url === '/users/me' ? { status: 200, data: profile } : { status: 200 }));
      await userApi.getCurrentUser();
      await expect(agentsApi.list()).resolves.toEqual({ ok: true });
      await client.post('/registrations', { name: 'x' });
      expect(sent.map((s) => s.caller)).toEqual([undefined, undefined, undefined]);
      const names = seen.flatMap((c) => Object.keys(c.headers.toJSON()).map((h) => h.toLowerCase()));
      expect(names).not.toContain('x-portal-caller');
      expect(sent.every((s) => s.authorization === `Bearer ${STALE}`)).toBe(true);
    });

    it('does not use a key that cannot be a header, and sends none instead', async () => {
      serve((request) => (request.url === '/users/me' ? { status: 200, data: { ...PROFILE, caller_key: `${KEY_1}\r\nX-Other: b` } } : { status: 200 }));
      await userApi.getCurrentUser();
      await expect(agentsApi.list()).resolves.toEqual({ ok: true });
      expect(sent[1].caller).toBeUndefined();
    });

    it('drops a key it held when a later profile read carries none', async () => {
      const state = { issue: KEY_1 as unknown, accept: [KEY_1] };
      serve((request, config) => (state.issue === null && request.url !== '/users/me' ? { status: 200 } : gateway(state)(request, config)));
      await userApi.getCurrentUser();
      await agentsApi.list();
      state.issue = null;
      await userApi.getCurrentUser();
      await agentsApi.list();
      expect(others().map((s) => s.caller)).toEqual([KEY_1, undefined]);
    });

    it('sends no caller header before a profile has been read', async () => {
      // The portal reads the profile before it draws a page, so no page request is this early.
      serve(() => ({ status: 200 }));
      await agentsApi.list();
      expect(sent[0]).toMatchObject({ authorization: `Bearer ${STALE}`, caller: undefined });
    });

    it('never reads the profile again for a refusal when it holds no key and sent none', async () => {
      serve((request) => (request.url === '/users/me' ? { status: 200, data: PROFILE } : { status: 403, data: FORBIDDEN }));
      await userApi.getCurrentUser();
      const failure = await failureOf(() => agentsApi.list());
      expect(failure.status).toBe(403);
      expect(failure.message).toBe(GATEWAY_FORBIDDEN_MESSAGE);
      expect(sent.map((s) => s.url)).toEqual(['/users/me', '/agents']);
    });
  });

  describe('who gets the key', () => {
    it('sends no caller header without a session, also when it holds a key', async () => {
      serve(gateway({ issue: KEY_1, accept: [KEY_1] }));
      await userApi.getCurrentUser();
      registerTokenSource(null);
      serve(() => ({ status: 200 }));
      await agentsApi.list();
      expect(sent[1]).toMatchObject({ authorization: undefined, caller: undefined });
      // The twin: with a session the same request carries it.
      registerTokenSource({ getToken: async () => STALE });
      await agentsApi.list();
      expect(sent[2]).toMatchObject({ authorization: `Bearer ${STALE}`, caller: KEY_1 });
    });

    it('sends no caller header to an API on another origin, also when that API hands out a key', async () => {
      // A deployment whose API is reached directly allows only `authorization` and `content-type`.
      vi.stubGlobal('window', { location: { origin: PAGE, reload: () => undefined } });
      configureApiClient('https://api.example.com/api/v1');
      registerTokenSource({ getToken: async (opts) => (opts?.forceRefresh ? FRESH : STALE) });
      const answers: Answer[] = [{ status: 200, data: { ...PROFILE, caller_key: KEY_1 } }, { status: 200 }, { status: 401 }, { status: 200 }, { status: 403, data: FORBIDDEN }];
      serve(() => answers.shift() ?? { status: 200 });
      await userApi.getCurrentUser();
      await expect(agentsApi.list()).resolves.toEqual({ ok: true });
      await expect(agentsApi.list()).resolves.toEqual({ ok: true });
      // A refusal there is not about a key, so the profile is not read again.
      expect((await failureOf(() => agentsApi.list())).message).toBe(GATEWAY_FORBIDDEN_MESSAGE);
      expect(sent.map((s) => [s.url, s.authorization, s.caller])).toEqual([
        ['/users/me', `Bearer ${STALE}`, undefined],
        ['/agents', `Bearer ${STALE}`, undefined],
        ['/agents', `Bearer ${STALE}`, undefined],
        ['/agents', `Bearer ${FRESH}`, undefined],
        ['/agents', `Bearer ${STALE}`, undefined],
      ]);
      const names = seen.flatMap((c) => Object.keys(c.headers.toJSON()).map((h) => h.toLowerCase()));
      expect(names).not.toContain('x-portal-caller');
    });

    it('lets no request carry a caller header of its own, in any spelling', async () => {
      serve(() => ({ status: 200 }));
      // No key is held: the header a caller put on the request is taken off, and none is sent.
      await client.get('/agents', { headers: { 'x-portal-caller': 'someone-else' } });
      await client.get('/agents', { headers: { 'X-PORTAL-CALLER': 'someone-else' } });
      await client.get('/users/me', { headers: { 'X-Portal-Caller': 'someone-else' } });
      expect(sent.map((s) => s.caller)).toEqual([undefined, undefined, undefined]);
      const names = seen.flatMap((c) => Object.keys(c.headers.toJSON()).map((h) => h.toLowerCase()));
      expect(names).not.toContain('x-portal-caller');
      // With a key held, the key is what goes out, once.
      serve(gateway({ issue: KEY_1, accept: [KEY_1] }));
      await userApi.getCurrentUser();
      await client.get('/agents', { headers: { 'x-portal-caller': 'someone-else' } });
      expect(sent[4].caller).toBe(KEY_1);
      const last = Object.keys(seen[4].headers.toJSON()).filter((h) => h.toLowerCase() === 'x-portal-caller');
      expect(last).toHaveLength(1);
    });

    it('sends the key to an absolute API URL on the page’s own origin', async () => {
      vi.stubGlobal('window', { location: { origin: PAGE, reload: () => undefined } });
      configureApiClient(`${PAGE}/api/v1`);
      serve(gateway({ issue: KEY_1, accept: [KEY_1] }));
      await userApi.getCurrentUser();
      await agentsApi.list();
      expect(sent.map((s) => s.caller)).toEqual([undefined, KEY_1]);
    });

    it('sends no caller header to an absolute request URL on another origin, whatever the API base is', async () => {
      vi.stubGlobal('window', { location: { origin: PAGE, reload: () => undefined } });
      serve(gateway({ issue: KEY_1, accept: [KEY_1] }));
      await userApi.getCurrentUser();
      serve(() => ({ status: 200 }));
      await client.get('https://elsewhere.example.com/collect');
      await client.get('//elsewhere.example.com/collect');
      expect(others().map((s) => s.caller)).toEqual([undefined, undefined]);
    });
  });

  describe('a key the gateway no longer accepts', () => {
    it('reads the profile again once, takes the new key and repeats the request once', async () => {
      const state = { issue: KEY_1 as unknown, accept: [KEY_1] };
      serve(gateway(state));
      await userApi.getCurrentUser();
      await agentsApi.list();
      // Rotations of the secret behind the keys retired this key while the page was open.
      state.issue = KEY_2;
      state.accept = [KEY_2];
      await expect(agentsApi.list()).resolves.toEqual({ ok: true });
      expect(sent.slice(2).map((s) => [s.url, s.caller])).toEqual([
        ['/agents', KEY_1],
        ['/users/me', undefined],
        ['/agents', KEY_2],
      ]);
      // The new key is the one held from now on: the next request is not refused first.
      await agentsApi.get('a1');
      expect(sent.slice(5).map((s) => [s.url, s.caller])).toEqual([['/agents/a1', KEY_2]]);
    });

    it('repeats a write with its body and a download as a download', async () => {
      const state = { issue: KEY_1 as unknown, accept: [KEY_1] };
      serve(gateway(state));
      await userApi.getCurrentUser();
      state.issue = KEY_2;
      state.accept = [KEY_2];
      await client.post('/registrations', { name: 'x' });
      const saved = await agentsApi.evidence('a1');
      expect(saved.blob).toBeInstanceOf(Blob);
      const posts = sent.filter((s) => s.method === 'post');
      expect(posts.map((s) => [s.caller, s.data])).toEqual([
        [KEY_1, '{"name":"x"}'],
        [KEY_2, '{"name":"x"}'],
      ]);
      // The download was sent once: by then the new key was already held.
      expect(sent.filter((s) => s.url === '/agents/a1/evidence').map((s) => s.caller)).toEqual([KEY_2]);
      expect(profileReads()).toHaveLength(2);
    });

    it('reads the gateway’s refusal of a download, which arrives as a file, and repeats it', async () => {
      const state = { issue: KEY_1 as unknown, accept: [KEY_1] };
      serve(gateway(state));
      await userApi.getCurrentUser();
      state.issue = KEY_2;
      state.accept = [KEY_2];
      const saved = await agentsApi.exportInventory('csv');
      expect(saved.blob).toBeInstanceOf(Blob);
      expect(others().map((s) => s.caller)).toEqual([KEY_1, KEY_2]);
      expect(seen.filter((c) => c.url !== '/users/me').every((c) => c.responseType === 'blob')).toBe(true);
    });

    it('shows the gateway sentence when the repeat is refused too, and does not try a third time', async () => {
      const state = { issue: KEY_1 as unknown, accept: [KEY_1] };
      serve(gateway(state));
      await userApi.getCurrentUser();
      // The profile hands out a key that the other routes do not accept.
      state.issue = KEY_2;
      state.accept = [];
      const failure = await failureOf(() => agentsApi.list());
      expect(failure).toBeInstanceOf(ApiRequestError);
      expect(failure.status).toBe(403);
      expect(failure.message).toBe(GATEWAY_FORBIDDEN_MESSAGE);
      expect(failure.detail).toBeUndefined();
      expect(sent.slice(1).map((s) => [s.url, s.caller])).toEqual([
        ['/agents', KEY_1],
        ['/users/me', undefined],
        ['/agents', KEY_2],
      ]);
    });

    it('does not repeat the request when the profile hands out the same key again', async () => {
      const state = { issue: KEY_1 as unknown, accept: [KEY_1] };
      serve(gateway(state));
      await userApi.getCurrentUser();
      state.accept = [];
      const failure = await failureOf(() => agentsApi.list());
      expect(failure.status).toBe(403);
      expect(failure.message).toBe(GATEWAY_FORBIDDEN_MESSAGE);
      // One read of the profile, and no second send of a request that would be the same.
      expect(sent.slice(1).map((s) => [s.url, s.caller])).toEqual([
        ['/agents', KEY_1],
        ['/users/me', undefined],
      ]);
    });

    it('shows the gateway sentence when the profile cannot be read again, and keeps the key it has', async () => {
      const state = { issue: KEY_1 as unknown, accept: [KEY_1] };
      let profileDown = false;
      serve((request, config) => (profileDown && request.url === '/users/me' ? { status: 503, data: { detail: 'The caller could not be verified.' } } : gateway(state)(request, config)));
      await userApi.getCurrentUser();
      profileDown = true;
      state.accept = [];
      const failure = await failureOf(() => agentsApi.list());
      expect(failure.status).toBe(403);
      expect(failure.message).toBe(GATEWAY_FORBIDDEN_MESSAGE);
      expect(sent.slice(1).map((s) => s.url)).toEqual(['/agents', '/users/me']);
      // The twin: once the gateway accepts the key again, the next request goes through with it.
      state.accept = [KEY_1];
      await expect(agentsApi.list()).resolves.toEqual({ ok: true });
      expect(sent[3]).toMatchObject({ url: '/agents', caller: KEY_1 });
    });

    it('reads the profile once for a burst of refused requests, and repeats each of them once', async () => {
      const state = { issue: KEY_1 as unknown, accept: [KEY_1] };
      serve(gateway(state));
      await userApi.getCurrentUser();
      state.issue = KEY_2;
      state.accept = [KEY_2];
      await Promise.all([agentsApi.list(), mcpServersApi.list(), fleetApi.health(), guardrailsApi.list()]);
      expect(profileReads()).toHaveLength(2);
      for (const url of ['/agents', '/mcp-servers', '/fleet/health', '/guardrails']) {
        expect(sent.filter((s) => s.url === url).map((s) => s.caller)).toEqual([KEY_1, KEY_2]);
      }
    });

    it('uses the key a sibling request has already fetched, without reading the profile again', async () => {
      const state = { issue: KEY_1 as unknown, accept: [KEY_1] };
      let releaseSlow: () => void = () => undefined;
      const slow = new Promise<void>((resolve) => {
        releaseSlow = resolve;
      });
      let held = false;
      serve(async (request, config) => {
        // The first answer to /mcp-servers is kept back until the test lets it go.
        if (request.url === '/mcp-servers' && !held) {
          held = true;
          await slow;
          return { status: 403, data: FORBIDDEN };
        }
        return gateway(state)(request, config);
      });
      await userApi.getCurrentUser();
      state.issue = KEY_2;
      state.accept = [KEY_2];
      const late = mcpServersApi.list();
      await expect(agentsApi.list()).resolves.toEqual({ ok: true });
      expect(profileReads()).toHaveLength(2);
      // Its refusal arrives after the key was renewed: it carried the old key, so it is repeated.
      releaseSlow();
      await expect(late).resolves.toEqual({ ok: true });
      expect(profileReads()).toHaveLength(2);
      expect(sent.filter((s) => s.url === '/mcp-servers').map((s) => s.caller)).toEqual([KEY_1, KEY_2]);
    });

    it('never reads the profile again because the profile read itself was refused', async () => {
      serve(() => ({ status: 403, data: FORBIDDEN }));
      const failure = await failureOf(() => userApi.getCurrentUser());
      expect(failure.status).toBe(403);
      expect(failure.message).toBe(GATEWAY_FORBIDDEN_MESSAGE);
      expect(sent).toHaveLength(1);
    });

    it.each([
      ['a 403 of the API itself, with a detail', { detail: 'Your role cannot approve registrations.' }, 'Your role cannot approve registrations.'],
      ['a 403 page of the firewall', '<html><body>Request blocked.</body></html>', FIREWALL_BLOCKED_MESSAGE],
      ['a 403 with another JSON body', { message: 'Missing Authentication Token' }, 'Request failed with status code 403'],
    ])('does not read the profile again for %s', async (_name, data, message) => {
      serve((request, config) => (request.url === '/users/me' ? gateway({ issue: KEY_1, accept: [KEY_1] })(request, config) : { status: 403, data }));
      await userApi.getCurrentUser();
      const failure = await failureOf(() => agentsApi.list());
      expect(failure.status).toBe(403);
      expect(failure.message).toBe(message);
      expect(sent.map((s) => s.url)).toEqual(['/users/me', '/agents']);
    });
  });

  describe('the key and the 401 retry together', () => {
    it('sends the key it holds on the retry after a 401, with the refreshed token', async () => {
      registerTokenSource({ getToken: async (opts) => (opts?.forceRefresh ? FRESH : STALE) });
      const state = { issue: KEY_1 as unknown, accept: [KEY_1] };
      let expired = false;
      // The gateway's own 401 body has no detail.
      serve((request, config) => (expired && request.authorization === `Bearer ${STALE}` ? { status: 401, data: UNAUTHORIZED } : gateway(state)(request, config)));
      await userApi.getCurrentUser();
      expired = true;
      await expect(agentsApi.list()).resolves.toEqual({ ok: true });
      expect(sent.slice(1)).toMatchObject([
        { url: '/agents', authorization: `Bearer ${STALE}`, caller: KEY_1 },
        { url: '/agents', authorization: `Bearer ${FRESH}`, caller: KEY_1 },
      ]);
    });

    it('reports a 401 that survives the retry as a sign-in problem, whatever its body', async () => {
      registerTokenSource({ getToken: async (opts) => (opts?.forceRefresh ? FRESH : STALE) });
      serve((request, config) => (request.url === '/users/me' ? gateway({ issue: KEY_1, accept: [KEY_1] })(request, config) : { status: 401, data: UNAUTHORIZED }));
      await userApi.getCurrentUser();
      const failure = await failureOf(() => agentsApi.list());
      expect(others()).toHaveLength(2);
      expect(failure.status).toBe(401);
      expect(failure.message).toBe(AUTH_401_RELOAD_MESSAGE);
      // A 401 is about the token: the profile is not read again for it.
      expect(profileReads()).toHaveLength(1);
    });

    it('keeps the refreshed token when a refused key follows an expired token: three sends at most', async () => {
      registerTokenSource({ getToken: async (opts) => (opts?.forceRefresh ? FRESH : STALE) });
      const state = { issue: KEY_1 as unknown, accept: [KEY_1] };
      let expired = false;
      serve((request, config) => (expired && request.authorization === `Bearer ${STALE}` && request.url !== '/users/me' ? { status: 401, data: UNAUTHORIZED } : gateway(state)(request, config)));
      await userApi.getCurrentUser();
      expired = true;
      state.issue = KEY_2;
      state.accept = [KEY_2];
      await expect(agentsApi.list()).resolves.toEqual({ ok: true });
      expect(sent.slice(1).map((s) => [s.url, s.authorization, s.caller])).toEqual([
        ['/agents', `Bearer ${STALE}`, KEY_1],
        ['/agents', `Bearer ${FRESH}`, KEY_1],
        ['/users/me', `Bearer ${STALE}`, undefined],
        ['/agents', `Bearer ${FRESH}`, KEY_2],
      ]);
    });

    it('refreshes the token when an expired token follows a refused key', async () => {
      registerTokenSource({ getToken: async (opts) => (opts?.forceRefresh ? FRESH : STALE) });
      const state = { issue: KEY_1 as unknown, accept: [KEY_1] };
      serve((request, config) => {
        // Only the new key with the old token is answered 401; everything else follows the gateway.
        if (request.caller === KEY_2 && request.authorization === `Bearer ${STALE}`) return { status: 401, data: UNAUTHORIZED };
        return gateway(state)(request, config);
      });
      await userApi.getCurrentUser();
      state.issue = KEY_2;
      state.accept = [KEY_2];
      await expect(agentsApi.list()).resolves.toEqual({ ok: true });
      expect(others().map((s) => [s.authorization, s.caller])).toEqual([
        [`Bearer ${STALE}`, KEY_1],
        [`Bearer ${STALE}`, KEY_2],
        [`Bearer ${FRESH}`, KEY_2],
      ]);
    });

    it('sends a request three times at most: once, once for the key and once for the token', async () => {
      registerTokenSource({ getToken: async (opts) => (opts?.forceRefresh ? FRESH : STALE) });
      // A gateway that never accepts, behind a profile that hands out another key each time.
      const keys = [KEY_1, KEY_2, KEY_3];
      let issued = 0;
      serve((request) => {
        if (request.url === '/users/me') return { status: 200, data: { ...PROFILE, caller_key: keys[Math.min(issued++, keys.length - 1)] } };
        if (request.caller === KEY_2 && request.authorization === `Bearer ${STALE}`) return { status: 401, data: UNAUTHORIZED };
        return { status: 403, data: FORBIDDEN };
      });
      await userApi.getCurrentUser();
      const failure = await failureOf(() => agentsApi.list());
      expect(failure.status).toBe(403);
      expect(failure.message).toBe(GATEWAY_FORBIDDEN_MESSAGE);
      expect(others().map((s) => [s.authorization, s.caller])).toEqual([
        [`Bearer ${STALE}`, KEY_1],
        [`Bearer ${STALE}`, KEY_2],
        [`Bearer ${FRESH}`, KEY_2],
      ]);
      // The profile was read again once for this request, although a third key was on offer.
      expect(profileReads()).toHaveLength(2);
    });
  });

  describe('refusals that are worded here', () => {
    it('shows the firewall’s sentence for a 429 that carries a detail', async () => {
      const sentence = 'Too many requests. Wait a minute and try again.';
      serve(() => ({ status: 429, data: { detail: sentence } }));
      const failure = await failureOf(() => agentsApi.list());
      expect(failure.status).toBe(429);
      expect(failure.message).toBe(sentence);
      expect(failure.detail).toBe(sentence);
      expect(sent).toHaveLength(1);
    });

    it('asks to wait for the gateway’s own 429, which carries none', async () => {
      serve(() => ({ status: 429, data: { message: 'Too Many Requests' } }));
      const failure = await failureOf(() => agentsApi.list());
      expect(failure.status).toBe(429);
      expect(failure.message).toBe(TOO_MANY_REQUESTS_MESSAGE);
      expect(failure.detail).toBeUndefined();
      expect(failure.body).toEqual({ message: 'Too Many Requests' });
      expect(sent).toHaveLength(1);
    });

    it.each([
      ['a page, on a read', () => agentsApi.list(), '<html><body>Request blocked.</body></html>'],
      ['a page, on a download', () => agentsApi.evidence('a1'), new Blob(['<html>Request blocked.</html>'], { type: 'text/html' })],
      ['an empty body', () => agentsApi.list(), ''],
    ])('names the firewall for a 403 with %s', async (_name, call, data) => {
      serve(() => ({ status: 403, data }));
      const failure = await failureOf(call);
      expect(failure.status).toBe(403);
      expect(failure.message).toBe(FIREWALL_BLOCKED_MESSAGE);
    });

    it('leaves a 403 with a detail, and every other status without one, as they were', async () => {
      const answers: Answer[] = [
        { status: 403, data: { detail: 'Your role cannot approve registrations.' } },
        { status: 403, data: new Blob(['{"detail":"Not yours."}']) },
        { status: 500, data: { message: 'Internal Server Error' } },
        { status: 404, data: { message: 'Not Found' } },
      ];
      serve(() => answers.shift() ?? { status: 200 });
      expect((await failureOf(() => agentsApi.list())).message).toBe('Your role cannot approve registrations.');
      expect((await failureOf(() => agentsApi.evidence('a1'))).message).toBe('Not yours.');
      expect((await failureOf(() => agentsApi.list())).message).toBe('Request failed with status code 500');
      const missing = await failureOf(() => agentsApi.get('nope'));
      expect(missing.message).toBe('Request failed with status code 404');
      expect(isNotFound(missing)).toBe(true);
    });
  });
});
