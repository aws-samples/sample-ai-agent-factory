// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { AxiosError, type AxiosAdapter } from 'axios';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AUTH_401_COUNT_KEY, AUTH_401_HALT_MESSAGE, AUTH_401_RELOAD_MESSAGE } from './authRetry';
import type { ApiRequestError } from './client';

/**
 * A 401 that persists, followed over several page loads.
 *
 * Each page load is a fresh copy of the API client (its decision about a 401 is kept for one
 * page load), in front of a session storage that survives a reload, a `reload` that is only
 * counted, and a stand-in for the API. A page that still asks for a reload after `LIMIT`
 * loads would reload without end.
 */
const PAGE = 'https://portal.example.com';
const LIMIT = 6;
const PROFILE = { email: 'a@example.com', role: 'viewer', role_level: 0, can_deploy: false, oid: null, name: null, tenants: [] };

interface Sent {
  load: number;
  method: string;
  url: string;
  authorization: unknown;
}
/** The status the stand-in answers a request with. */
type Route = (request: Sent) => number;
type Page = typeof import('./client');

let store: Map<string, string>;
let writes: [string, string][];
let reloads: number;
let loads: number;
let sent: Sent[];
let route: Route;
/** What the sign-in provider hands out: a cached token, and another one when asked to renew. Null: no session to renew. */
let tokens: { cached: string | null; renewed: string | null };

const standIn: AxiosAdapter = async (config) => {
  const request: Sent = { load: loads, method: (config.method ?? 'get').toLowerCase(), url: config.url ?? '', authorization: config.headers.get('Authorization') };
  sent.push(request);
  const status = route(request);
  const data = status === 200 ? (request.url === '/users/me' ? PROFILE : { ok: true }) : { message: 'Unauthorized' };
  const response = { data, status, statusText: '', headers: {}, config };
  if (status >= 200 && status < 300) return response;
  throw new AxiosError(`Request failed with status code ${status}`, 'ERR_BAD_REQUEST', config, null, response);
};

/** A page load: everything the page holds in memory starts again, session storage stays. */
async function openPage(): Promise<Page> {
  loads += 1;
  vi.resetModules();
  const page = await import('./client');
  const { registerTokenSource } = await import('../auth/tokenBroker');
  registerTokenSource({ getToken: async (opts) => (opts?.forceRefresh ? tokens.renewed : tokens.cached) });
  page.configureApiClient('/api/v1');
  page.default.defaults.adapter = standIn;
  return page;
}

/**
 * Loads the page and runs `visit` on it, then again for as long as the load before asked for
 * a reload, as a browser would. Answers what each load ended on.
 */
async function browse<T>(visit: (page: Page) => Promise<T>): Promise<{ loads: number; endless: boolean; last: T }> {
  const first = loads;
  for (;;) {
    const before = reloads;
    const last = await visit(await openPage());
    const reloaded = reloads > before;
    if (!reloaded || loads - first >= LIMIT) return { loads: loads - first, endless: reloaded, last };
  }
}

const failureOf = async (call: () => Promise<unknown>) => (await call().catch((e: unknown) => e)) as ApiRequestError;
/** Reads the profile, as the portal does before it draws a page, then what the page asks for. */
const fleetPage = async (page: Page) => {
  await page.userApi.getCurrentUser();
  return Promise.all([failureOf(() => page.agentsApi.list()), failureOf(() => page.fleetApi.health())]);
};
const sentIn = (load: number) => sent.filter((s) => s.load === load).map((s) => s.url);

beforeEach(() => {
  store = new Map();
  writes = [];
  reloads = 0;
  loads = 0;
  sent = [];
  route = () => 200;
  tokens = { cached: 'stale-token', renewed: 'fresh-token' };
  vi.stubGlobal('sessionStorage', {
    getItem: (key: string) => store.get(key) ?? null,
    setItem: (key: string, value: string) => {
      writes.push([key, value]);
      store.set(key, value);
    },
    removeItem: (key: string) => void store.delete(key),
  });
  vi.stubGlobal('window', { location: { origin: PAGE, reload: () => void (reloads += 1) } });
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.resetModules();
});

describe('a 401 that persists', () => {
  it('reloads the page once and then says so, when the profile read answers and every other route answers 401', async () => {
    // A deployment that does not pass the caller header on, or a profile without a caller key
    // behind a gateway that asks for one.
    route = (request) => (request.url === '/users/me' ? 200 : 401);
    const run = await browse(fleetPage);
    expect(run.endless).toBe(false);
    expect(run.loads).toBe(2);
    expect(reloads).toBe(1);
    expect(run.last.map((failure) => [failure.status, failure.message])).toEqual([
      [401, AUTH_401_HALT_MESSAGE],
      [401, AUTH_401_HALT_MESSAGE],
    ]);
    // Each load: the profile once, and each refused request once more with the renewed token.
    for (const load of [1, 2]) {
      expect(sentIn(load).sort()).toEqual(['/agents', '/agents', '/fleet/health', '/fleet/health', '/users/me']);
    }
    expect(sent.filter((s) => s.url !== '/users/me').map((s) => s.authorization)).toEqual(
      expect.arrayContaining(['Bearer stale-token', 'Bearer fresh-token']),
    );
    expect(store.get(AUTH_401_COUNT_KEY)).toBe('1');
  });

  it('halts at once when the page is loaded again by hand after that: no reload of its own', async () => {
    route = (request) => (request.url === '/users/me' ? 200 : 401);
    await browse(fleetPage);
    for (let again = 0; again < 3; again += 1) {
      const run = await browse(fleetPage);
      expect(run.loads).toBe(1);
      expect(run.last.map((failure) => failure.message)).toEqual([AUTH_401_HALT_MESSAGE, AUTH_401_HALT_MESSAGE]);
    }
    expect(reloads).toBe(1);
  });

  it('reloads once and then says so when the profile read itself answers 401', async () => {
    route = () => 401;
    const run = await browse((page) => failureOf(() => page.userApi.getCurrentUser()));
    expect(run.endless).toBe(false);
    expect(run.loads).toBe(2);
    expect(reloads).toBe(1);
    expect([run.last.status, run.last.message]).toEqual([401, AUTH_401_HALT_MESSAGE]);
    // Retry on the page reads again, with a renewed token, and stays: no reload, the same sentence.
    const page = await import('./client');
    const retried = await failureOf(() => page.userApi.getCurrentUser());
    expect(retried.message).toBe(AUTH_401_HALT_MESSAGE);
    expect(reloads).toBe(1);
    expect(sentIn(2)).toEqual(['/users/me', '/users/me', '/users/me', '/users/me']);
  });

  it.each([
    ['the one that answers first', (page: Page) => page.agentsApi.list().then(() => failureOf(() => page.fleetApi.health()))],
    ['the one that answers last', (page: Page) => failureOf(() => page.fleetApi.health()).then((failure) => page.agentsApi.list().then(() => failure))],
    ['one of a burst', (page: Page) => Promise.all([page.agentsApi.list(), failureOf(() => page.fleetApi.health()), page.mcpServersApi.list()]).then(([, failure]) => failure)],
  ])('reloads once and then says so when one route answers 401 and another answers, the answering one being %s', async (_name, requests) => {
    // One function of the API that does not accept the token the others accept.
    route = (request) => (request.url === '/fleet/health' ? 401 : 200);
    const run = await browse(async (page) => {
      await page.userApi.getCurrentUser();
      return requests(page);
    });
    expect(run.endless).toBe(false);
    expect(run.loads).toBe(2);
    expect(reloads).toBe(1);
    expect(run.last.message).toBe(AUTH_401_HALT_MESSAGE);
    // The page loaded again by hand halts at once, whatever succeeded beside the 401.
    const again = await browse(async (page) => {
      await page.userApi.getCurrentUser();
      return requests(page);
    });
    expect(again.loads).toBe(1);
    expect(again.last.message).toBe(AUTH_401_HALT_MESSAGE);
    expect(reloads).toBe(1);
  });

  it('reloads once and then says so for a session that cannot be renewed, which sends no token at all', async () => {
    tokens = { cached: null, renewed: null };
    route = (request) => (typeof request.authorization === 'string' ? 200 : 401);
    const run = await browse((page) => failureOf(() => page.userApi.getCurrentUser()));
    expect(run.loads).toBe(2);
    expect(reloads).toBe(1);
    expect(run.last.message).toBe(AUTH_401_HALT_MESSAGE);
    // Nothing to renew, so nothing is sent a second time.
    expect(sent.map((s) => [s.load, s.authorization])).toEqual([[1, undefined], [2, undefined]]);
  });
});

describe('what the count remembers', () => {
  it('is written once before the reload, and written back as it was found at the halt', async () => {
    route = (request) => (request.url === '/users/me' ? 200 : 401);
    await browse(fleetPage);
    expect(writes).toEqual([
      [AUTH_401_COUNT_KEY, '1'],
      [AUTH_401_COUNT_KEY, '1'],
    ]);
    expect([...store.keys()]).toEqual([AUTH_401_COUNT_KEY]);
  });

  it('is not removed by a successful profile read', async () => {
    store.set(AUTH_401_COUNT_KEY, '1');
    const page = await openPage();
    await page.userApi.getCurrentUser();
    await page.default.get('/users/me', { params: { t: 1 } });
    expect(store.get(AUTH_401_COUNT_KEY)).toBe('1');
    expect(sent.every((s) => s.authorization === 'Bearer stale-token')).toBe(true);
  });

  it('is removed by a request of another route that succeeds with a token: the twin of the profile read', async () => {
    store.set(AUTH_401_COUNT_KEY, '1');
    const page = await openPage();
    await page.userApi.getCurrentUser();
    expect(store.has(AUTH_401_COUNT_KEY)).toBe(true);
    await page.agentsApi.list();
    expect(store.has(AUTH_401_COUNT_KEY)).toBe(false);
  });

  it('is not removed by a request that succeeds without a token', async () => {
    store.set(AUTH_401_COUNT_KEY, '1');
    tokens = { cached: null, renewed: null };
    const page = await openPage();
    await page.agentsApi.list();
    expect(sent[0].authorization).toBeUndefined();
    expect(store.get(AUTH_401_COUNT_KEY)).toBe('1');
  });

  it('is not removed by a success that arrives while the reload is on its way', async () => {
    // The first 401 of a page load has asked for the reload. A sibling request answers before
    // the page is gone: the page load that follows must still find the count.
    route = (request) => (request.url === '/fleet/health' ? 401 : 200);
    const page = await openPage();
    await page.userApi.getCurrentUser();
    const refused = await failureOf(() => page.fleetApi.health());
    expect(refused.message).toBe(AUTH_401_RELOAD_MESSAGE);
    expect(reloads).toBe(1);
    await page.agentsApi.list();
    await page.mcpServersApi.list();
    expect(store.get(AUTH_401_COUNT_KEY)).toBe('1');
  });

  it('is not removed by a success after the halt either, so the next page load halts too', async () => {
    store.set(AUTH_401_COUNT_KEY, '1');
    route = (request) => (request.url === '/fleet/health' ? 401 : 200);
    const page = await openPage();
    await page.userApi.getCurrentUser();
    expect((await failureOf(() => page.fleetApi.health())).message).toBe(AUTH_401_HALT_MESSAGE);
    await page.agentsApi.list();
    expect(store.get(AUTH_401_COUNT_KEY)).toBe('1');
    expect(reloads).toBe(0);
  });
});

describe('what a page load decides on', () => {
  it('is the count it found at its first request, not what is stored when the 401 arrives', async () => {
    store.set(AUTH_401_COUNT_KEY, '1');
    route = (request) => (request.url === '/fleet/health' ? 401 : 200);
    const page = await openPage();
    await page.userApi.getCurrentUser();
    // Something removes the count while the page load runs: here a sibling request that succeeds.
    await page.agentsApi.list();
    expect(store.has(AUTH_401_COUNT_KEY)).toBe(false);
    const refused = await failureOf(() => page.fleetApi.health());
    expect(refused.message).toBe(AUTH_401_HALT_MESSAGE);
    expect(reloads).toBe(0);
    // And the count is back for the page load that follows.
    expect(store.get(AUTH_401_COUNT_KEY)).toBe('1');
  });

  it('honours a count that was removed before the first request: a sign-in that this page load completed', async () => {
    store.set(AUTH_401_COUNT_KEY, '1');
    route = () => 401;
    const page = await openPage();
    // What a sign-in provider does after the redirect back, before any request is sent.
    store.delete(AUTH_401_COUNT_KEY);
    const refused = await failureOf(() => page.userApi.getCurrentUser());
    expect(refused.message).toBe(AUTH_401_RELOAD_MESSAGE);
    expect(reloads).toBe(1);
    expect(store.get(AUTH_401_COUNT_KEY)).toBe('1');
  });

  it('decides once: a burst of refused requests shares one reload, and later ones cause none', async () => {
    route = (request) => (request.url === '/users/me' ? 200 : 401);
    const page = await openPage();
    await page.userApi.getCurrentUser();
    const burst = await Promise.all([failureOf(() => page.agentsApi.list()), failureOf(() => page.fleetApi.health()), failureOf(() => page.mcpServersApi.list())]);
    expect(burst.map((failure) => failure.message)).toEqual([AUTH_401_RELOAD_MESSAGE, AUTH_401_RELOAD_MESSAGE, AUTH_401_RELOAD_MESSAGE]);
    expect((await failureOf(() => page.guardrailsApi.list())).message).toBe(AUTH_401_RELOAD_MESSAGE);
    expect(reloads).toBe(1);
    expect(writes).toEqual([[AUTH_401_COUNT_KEY, '1']]);
  });
});

describe('an incident that ends', () => {
  it('does not reload at all for a token that only had to be renewed', async () => {
    route = (request) => (request.authorization === 'Bearer stale-token' && request.url !== '/users/me' ? 401 : 200);
    const run = await browse(async (page) => {
      await page.userApi.getCurrentUser();
      return Promise.all([page.agentsApi.list(), page.fleetApi.health()]);
    });
    expect(run.loads).toBe(1);
    expect(reloads).toBe(0);
    expect(writes).toEqual([]);
  });

  it('gives the next 401 its one reload again once the reload has helped', async () => {
    // First incident: a 401 that the reload cures.
    let broken = true;
    route = (request) => (broken && request.url !== '/users/me' ? 401 : 200);
    const first = await browse(async (page) => {
      await page.userApi.getCurrentUser();
      const failure = await failureOf(() => page.agentsApi.list());
      broken = false;
      return failure;
    });
    expect(first.loads).toBe(2);
    expect(reloads).toBe(1);
    // The reload helped: the request succeeded, so the count is gone.
    expect(store.has(AUTH_401_COUNT_KEY)).toBe(false);
    // Second incident, later, in a page load of its own: it reloads once again and then halts.
    route = (request) => (request.url === '/users/me' ? 200 : 401);
    const second = await browse(fleetPage);
    expect(second.loads).toBe(2);
    expect(reloads).toBe(2);
    expect(second.last[0].message).toBe(AUTH_401_HALT_MESSAGE);
  });

  it('works again in the page load after the halt once the API accepts the session, and forgets the incident', async () => {
    route = (request) => (request.url === '/users/me' ? 200 : 401);
    await browse(fleetPage);
    expect(store.get(AUTH_401_COUNT_KEY)).toBe('1');
    // The deployment was corrected. The person loads the page again.
    route = () => 200;
    const page = await openPage();
    await page.userApi.getCurrentUser();
    await expect(page.agentsApi.list()).resolves.toEqual({ ok: true });
    expect(store.has(AUTH_401_COUNT_KEY)).toBe(false);
    expect(reloads).toBe(1);
  });
});

describe('who removes the count (source text)', () => {
  const sources = import.meta.glob('../**/*.{ts,tsx}', { query: '?raw', import: 'default', eager: true }) as Record<string, string>;
  const production = Object.entries(sources).filter(([path]) => !path.endsWith('.test.ts'));
  const naming = (pattern: RegExp) => production.filter(([, text]) => pattern.test(text)).map(([path]) => path).sort();

  it('finds the source files', () => {
    expect(production.length).toBeGreaterThan(40);
  });

  it('is the API client and the two sign-in page starts, through one function', () => {
    expect(naming(/endAuth401Incident\(/)).toEqual(['../auth/cognito/cognitoStartup.ts', '../auth/entra/entraStartup.ts', './authRetry.ts', './client.ts']);
    // Nothing else names the key. The agents list keeps a key of its own in the same storage
    // (the "My tenants" switch), and no other file uses that storage.
    expect(naming(/AUTH_401_COUNT_KEY|afp\.auth\.401count/)).toEqual(['./authRetry.ts', './client.ts']);
    expect(naming(/safeStorage\b/)).toEqual(['../components/governance/AgentsList.tsx', './authRetry.ts', './client.ts']);
    expect(sources['../components/governance/AgentsList.tsx']).not.toMatch(/AUTH_401|401count/);
    expect(sources['./authRetry.ts'].match(/safeStorage\.remove\(/g)).toHaveLength(1);
    expect(sources['./client.ts']).not.toMatch(/safeStorage\.remove\(/);
  });

  it('is no sign-in provider at a page start with a session that was already there', () => {
    for (const provider of ['../auth/cognito/CognitoProvider.tsx', '../auth/entra/EntraProvider.tsx']) {
      expect(sources[provider]).toBeDefined();
      expect(sources[provider]).not.toMatch(/authRetry|endAuth401Incident|AUTH_401|safeStorage/);
    }
  });

  it('is each sign-in page start once, after the redirect back was redeemed', () => {
    const cognito = sources['../auth/cognito/cognitoStartup.ts'];
    expect(cognito.match(/endAuth401Incident\(/g)).toHaveLength(1);
    expect(cognito.indexOf('manager.signinRedirectCallback()')).toBeLessThan(cognito.indexOf('endAuth401Incident();'));
    const entra = sources['../auth/entra/entraStartup.ts'];
    expect(entra.match(/endAuth401Incident\(/g)).toHaveLength(1);
    expect(entra.indexOf('client.handleRedirectPromise()')).toBeLessThan(entra.indexOf('endAuth401Incident();'));
  });

  it('is the client only for an answer of another route than the profile read, and before any 401 was decided', () => {
    const client = sources['./client.ts'];
    expect(client).toContain('if (latched401 === null && clearsAuth401Suspicion(headers?.Authorization, isProfileRequest(method, url))) {');
    expect(client.match(/endAuth401Incident\(/g)).toHaveLength(1);
    // The decision reads what the page load found at its start, and stores one thing.
    expect(client).toContain('const attempts = attemptsBeforeThisLoad();');
    expect(client).toContain('safeStorage.write(AUTH_401_COUNT_KEY, String(countAfter401(latched401, attempts)));');
    expect(client.match(/safeStorage\.read\(/g)).toHaveLength(1);
  });
});
