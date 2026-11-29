// SPDX-License-Identifier: Apache-2.0
// Derived from Agentic Governance Platform (Apache-2.0); modified for the Agent Factory Portal.
import { AxiosError, type AxiosAdapter, type InternalAxiosRequestConfig } from 'axios';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import client, {
  ApiRequestError,
  MAX_ERROR_BODY_BYTES,
  agentMcpGrantsApi,
  agentOpsApi,
  agentsApi,
  catalogApi,
  configureApiClient,
  errorBodyOf,
  fleetApi,
  formatApiErrorDetail,
  governanceGraphApi,
  guardrailsApi,
  isNotFound,
  mcpServersApi,
  observabilityApi,
  userApi,
} from './client';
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

  it('reports other failures with the API detail and the status', async () => {
    respondWith([404]);
    const failure = await agentsApi.get('missing').catch((e: unknown) => e);
    expect(failure).toBeInstanceOf(ApiRequestError);
    expect((failure as ApiRequestError).message).toBe('Agent not found');
    expect(isNotFound(failure)).toBe(true);
    respondWith([500], { detail: 'boom' });
    expect(isNotFound(await agentsApi.list().catch((e: unknown) => e))).toBe(false);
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
    // No response at all: the transport's own message, no status.
    client.defaults.adapter = async (config) => {
      throw new AxiosError('Network Error', 'ERR_NETWORK', config);
    };
    const offline = (await agentsApi.evidence('a1').catch((e: unknown) => e)) as ApiRequestError;
    expect(offline.message).toBe('Network Error');
    expect(offline.status).toBeUndefined();
  });
});

describe('the caller header and refusals in front of the API', () => {
  const originalAdapter = client.defaults.adapter;
  const PAGE = 'https://portal.example.com';
  let seen: InternalAxiosRequestConfig[];
  // Recorded at call time: a retry reuses and mutates the same request config object.
  let sent: { authorization: unknown; caller: unknown }[];

  const b64url = (text: string): string =>
    btoa(text).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
  const tokenWith = (payload: unknown): string => `${b64url('{"alg":"RS256"}')}.${b64url(JSON.stringify(payload))}.sig`;
  const STALE = tokenWith({ sub: 'sub-stale', oid: 'oid-stale' });
  const FRESH = tokenWith({ sub: 'sub-fresh', oid: 'oid-fresh' });

  function respondWith(answers: { status: number; data?: unknown }[]) {
    const queue = [...answers];
    const adapter: AxiosAdapter = async (config) => {
      seen.push(config);
      sent.push({ authorization: config.headers.get('Authorization'), caller: config.headers.get(CALLER_HEADER) });
      const answer = queue.shift() ?? { status: 200 };
      const data = answer.status === 200 ? (answer.data ?? { ok: true }) : answer.data;
      const response = { data, status: answer.status, statusText: '', headers: {}, config };
      if (answer.status >= 200 && answer.status < 300) return response;
      throw new AxiosError(`Request failed with status code ${answer.status}`, 'ERR_BAD_REQUEST', config, null, response);
    };
    client.defaults.adapter = adapter;
  }
  const failureOf = async (call: () => Promise<unknown>) => (await call().catch((e: unknown) => e)) as ApiRequestError;

  beforeEach(() => {
    seen = [];
    sent = [];
    configureApiClient('/api/v1', { authProvider: 'cognito' });
  });
  afterEach(() => {
    client.defaults.adapter = originalAdapter;
    registerTokenSource(null);
    configureApiClient('/api/v1');
    vi.unstubAllGlobals();
  });

  it('sends the subject of the token it sends, for Amazon Cognito', async () => {
    registerTokenSource({ getToken: async () => STALE });
    respondWith([{ status: 200 }]);
    await agentsApi.list();
    expect(seen[0].baseURL).toBe('/api/v1');
    expect(sent).toEqual([{ authorization: `Bearer ${STALE}`, caller: 'sub-stale' }]);
  });

  it('sends the object id of the token for Microsoft Entra ID', async () => {
    configureApiClient('/api/v1', { authProvider: 'entra' });
    registerTokenSource({ getToken: async () => STALE });
    respondWith([{ status: 200 }]);
    await agentsApi.list();
    expect(sent).toEqual([{ authorization: `Bearer ${STALE}`, caller: 'oid-stale' }]);
  });

  it('sends it on a write and on a download as on a read', async () => {
    registerTokenSource({ getToken: async () => STALE });
    respondWith([{ status: 200 }, { status: 200, data: new Blob(['{}']) }]);
    await client.post('/registrations', { name: 'x' });
    await agentsApi.evidence('a1');
    expect(sent.map((s) => s.caller)).toEqual(['sub-stale', 'sub-stale']);
  });

  it('sends the refreshed token’s subject on the retry after a 401', async () => {
    registerTokenSource({ getToken: async (opts) => (opts?.forceRefresh ? FRESH : STALE) });
    // The gateway's own 401 body has no detail.
    respondWith([{ status: 401, data: { message: 'Unauthorized' } }, { status: 200 }]);
    await expect(agentsApi.list()).resolves.toEqual({ ok: true });
    expect(sent).toEqual([
      { authorization: `Bearer ${STALE}`, caller: 'sub-stale' },
      { authorization: `Bearer ${FRESH}`, caller: 'sub-fresh' },
    ]);
  });

  it('drops the header on the retry when the refreshed token has no readable subject', async () => {
    registerTokenSource({ getToken: async (opts) => (opts?.forceRefresh ? 'opaque-token' : STALE) });
    respondWith([{ status: 401, data: { message: 'Unauthorized' } }, { status: 200 }]);
    await agentsApi.list();
    expect(sent).toEqual([
      { authorization: `Bearer ${STALE}`, caller: 'sub-stale' },
      { authorization: 'Bearer opaque-token', caller: undefined },
    ]);
  });

  it('reports a 401 that survives the retry as a sign-in problem, whatever its body', async () => {
    registerTokenSource({ getToken: async (opts) => (opts?.forceRefresh ? FRESH : STALE) });
    respondWith([
      { status: 401, data: { message: 'Unauthorized' } },
      { status: 401, data: { message: 'Unauthorized' } },
    ]);
    const failure = await failureOf(() => agentsApi.list());
    expect(sent).toHaveLength(2);
    expect(failure.status).toBe(401);
    expect(failure.message).toBe(AUTH_401_RELOAD_MESSAGE);
  });

  it('sends no caller header when the token cannot be decoded, and still sends the token', async () => {
    registerTokenSource({ getToken: async () => 'opaque-token' });
    respondWith([{ status: 200 }]);
    await agentsApi.list();
    expect(sent).toEqual([{ authorization: 'Bearer opaque-token', caller: undefined }]);
  });

  it('sends no caller header without a session or without a configured provider', async () => {
    respondWith([{ status: 200 }, { status: 200 }]);
    await agentsApi.list();
    configureApiClient('/api/v1');
    registerTokenSource({ getToken: async () => STALE });
    await agentsApi.list();
    expect(sent).toEqual([
      { authorization: undefined, caller: undefined },
      { authorization: `Bearer ${STALE}`, caller: undefined },
    ]);
  });

  it('sends no caller header to an API on another origin, which works as before', async () => {
    // A deployment whose API is reached directly allows only `authorization` and `content-type`.
    vi.stubGlobal('window', { location: { origin: PAGE, reload: () => undefined } });
    configureApiClient('https://api.example.com/api/v1', { authProvider: 'cognito' });
    registerTokenSource({ getToken: async (opts) => (opts?.forceRefresh ? FRESH : STALE) });
    respondWith([{ status: 200 }, { status: 401 }, { status: 200 }]);
    await expect(agentsApi.list()).resolves.toEqual({ ok: true });
    await expect(agentsApi.list()).resolves.toEqual({ ok: true });
    expect(sent).toEqual([
      { authorization: `Bearer ${STALE}`, caller: undefined },
      { authorization: `Bearer ${STALE}`, caller: undefined },
      { authorization: `Bearer ${FRESH}`, caller: undefined },
    ]);
    const names = seen.flatMap((c) => Object.keys(c.headers.toJSON()).map((h) => h.toLowerCase()));
    expect(names).not.toContain('x-portal-caller');
  });

  it('sends the caller header to an absolute API URL on the page’s own origin', async () => {
    vi.stubGlobal('window', { location: { origin: PAGE, reload: () => undefined } });
    configureApiClient(`${PAGE}/api/v1`, { authProvider: 'cognito' });
    registerTokenSource({ getToken: async () => STALE });
    respondWith([{ status: 200 }]);
    await agentsApi.list();
    expect(sent).toEqual([{ authorization: `Bearer ${STALE}`, caller: 'sub-stale' }]);
  });

  it('shows the firewall’s sentence for a 429 that carries a detail', async () => {
    const sentence = 'Too many requests. Wait a minute and try again.';
    respondWith([{ status: 429, data: { detail: sentence } }]);
    const failure = await failureOf(() => agentsApi.list());
    expect(failure.status).toBe(429);
    expect(failure.message).toBe(sentence);
    expect(failure.detail).toBe(sentence);
  });

  it('asks to wait for the gateway’s own 429, which carries none', async () => {
    respondWith([{ status: 429, data: { message: 'Too Many Requests' } }]);
    const failure = await failureOf(() => agentsApi.list());
    expect(failure.status).toBe(429);
    expect(failure.message).toBe(TOO_MANY_REQUESTS_MESSAGE);
    expect(failure.detail).toBeUndefined();
    expect(failure.body).toEqual({ message: 'Too Many Requests' });
  });

  it('names the gateway for its 403 and does not retry it', async () => {
    registerTokenSource({ getToken: async (opts) => (opts?.forceRefresh ? FRESH : STALE) });
    respondWith([{ status: 403, data: { message: 'Forbidden' } }, { status: 200 }]);
    const failure = await failureOf(() => agentsApi.list());
    expect(sent).toHaveLength(1);
    expect(failure.status).toBe(403);
    expect(failure.message).toBe(GATEWAY_FORBIDDEN_MESSAGE);
    expect(failure.detail).toBeUndefined();
  });

  it.each([
    ['a page, on a read', () => agentsApi.list(), '<html><body>Request blocked.</body></html>'],
    ['a page, on a download', () => agentsApi.evidence('a1'), new Blob(['<html>Request blocked.</html>'], { type: 'text/html' })],
    ['an empty body', () => agentsApi.list(), ''],
  ])('names the firewall for a 403 with %s', async (_name, call, data) => {
    respondWith([{ status: 403, data }]);
    const failure = await failureOf(call);
    expect(failure.status).toBe(403);
    expect(failure.message).toBe(FIREWALL_BLOCKED_MESSAGE);
  });

  it('leaves a 403 with a detail, and every other status without one, as they were', async () => {
    respondWith([
      { status: 403, data: { detail: 'Your role cannot approve registrations.' } },
      { status: 403, data: new Blob(['{"detail":"Not yours."}']) },
      { status: 500, data: { message: 'Internal Server Error' } },
      { status: 404, data: { message: 'Not Found' } },
    ]);
    expect((await failureOf(() => agentsApi.list())).message).toBe('Your role cannot approve registrations.');
    expect((await failureOf(() => agentsApi.evidence('a1'))).message).toBe('Not yours.');
    expect((await failureOf(() => agentsApi.list())).message).toBe('Request failed with status code 500');
    const missing = await failureOf(() => agentsApi.get('nope'));
    expect(missing.message).toBe('Request failed with status code 404');
    expect(isNotFound(missing)).toBe(true);
  });
});
