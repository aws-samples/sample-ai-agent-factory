// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { AxiosError, type AxiosAdapter } from 'axios';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AUTH_401_COUNT_KEY, AUTH_401_HALT_MESSAGE, AUTH_401_RELOAD_MESSAGE } from '../../api/authRetry';
import type { ApiRequestError } from '../../api/client';
import providerSrc from './CognitoProvider.tsx?raw';
import { completeSignIn, type StartupUser } from './cognitoStartup';

const CALLBACK = { pathname: '/auth/callback', search: '?code=one-time-code&state=abc' };
const REFUSED = { pathname: '/auth/callback', search: '?error=access_denied&state=abc' };
const HOME = { pathname: '/', search: '' };
const ALREADY_REDEEMED = 'No matching state found in storage';

interface FakeUser extends StartupUser {
  id_token: string;
}

let store: Map<string, string>;

/** A stand-in for the library's manager: the session it holds in storage, and how it redeems a redirect. */
function manager(held: FakeUser | null, redeem: () => Promise<FakeUser | null | undefined> = async () => held) {
  const calls: string[] = [];
  return {
    calls,
    getUser: async () => {
      calls.push('getUser');
      return held;
    },
    signinRedirectCallback: async () => {
      calls.push('signinRedirectCallback');
      return redeem();
    },
  };
}
const user = (extra: Partial<FakeUser> = {}): FakeUser => ({ id_token: 'id-token', expired: false, ...extra });
const refuse = (message: string) => async (): Promise<never> => {
  throw new Error(message);
};

beforeEach(() => {
  store = new Map();
  vi.stubGlobal('sessionStorage', {
    getItem: (key: string) => store.get(key) ?? null,
    setItem: (key: string, value: string) => void store.set(key, value),
    removeItem: (key: string) => void store.delete(key),
  });
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.resetModules();
});

describe('completeSignIn on a page load that is not the redirect', () => {
  it.each([
    ['the start page', HOME],
    ['a page with a query', { pathname: '/agents', search: '?risk=high' }],
    ['the callback path without an answer', { pathname: '/auth/callback', search: '' }],
    ['the callback path with a code and no state', { pathname: '/auth/callback', search: '?code=abc' }],
    ['another path with a code and a state', { pathname: '/agents', search: '?code=abc&state=xyz' }],
  ])('takes the session in storage on %s, and leaves the count of reloads after a 401 alone', async (_name, address) => {
    store.set(AUTH_401_COUNT_KEY, '1');
    const held = user();
    const cognito = manager(held);
    await expect(completeSignIn(cognito, address)).resolves.toEqual({ user: held, returnPath: '/' });
    expect(cognito.calls).toEqual(['getUser']);
    // A session that was already there says nothing about whether the API accepts it.
    expect(store.get(AUTH_401_COUNT_KEY)).toBe('1');
  });

  it('answers no session when storage holds none, and still leaves the count alone', async () => {
    store.set(AUTH_401_COUNT_KEY, '1');
    await expect(completeSignIn(manager(null), HOME)).resolves.toEqual({ user: null, returnPath: '/' });
    expect(store.get(AUTH_401_COUNT_KEY)).toBe('1');
  });

  it('hands over an expired session as it is: the provider shows the sign-in page for it', async () => {
    store.set(AUTH_401_COUNT_KEY, '1');
    const held = user({ expired: true });
    await expect(completeSignIn(manager(held), HOME)).resolves.toEqual({ user: held, returnPath: '/' });
    expect(store.get(AUTH_401_COUNT_KEY)).toBe('1');
  });
});

describe('completeSignIn on the redirect back from the identity provider', () => {
  it('redeems the answer, and removes the count: a sign-in was completed', async () => {
    store.set(AUTH_401_COUNT_KEY, '1');
    const signedIn = user({ state: '/agents/a-1?tab=cost' });
    const cognito = manager(null, async () => signedIn);
    await expect(completeSignIn(cognito, CALLBACK)).resolves.toEqual({ user: signedIn, returnPath: '/agents/a-1?tab=cost' });
    expect(cognito.calls).toEqual(['signinRedirectCallback']);
    expect(store.has(AUTH_401_COUNT_KEY)).toBe(false);
  });

  it('removes nothing else from storage', async () => {
    store.set(AUTH_401_COUNT_KEY, '1');
    store.set('oidc.user:example', '{}');
    store.set('afp.agents.myTenants', '1');
    await completeSignIn(manager(null, async () => user()), CALLBACK);
    expect([...store.keys()].sort()).toEqual(['afp.agents.myTenants', 'oidc.user:example']);
  });

  it('opens the start page when the answer names no path, or one that could leave the site', async () => {
    for (const state of [undefined, null, 7, '', 'agents', 'https://elsewhere.example.com/', '//elsewhere.example.com', '/auth/callback?code=x&state=y']) {
      const result = await completeSignIn(manager(null, async () => user({ state })), CALLBACK);
      expect(result.returnPath).toBe('/');
    }
  });

  it('answers no session when the library redeems the answer and hands over none', async () => {
    await expect(completeSignIn(manager(null, async () => undefined), CALLBACK)).resolves.toEqual({ user: null, returnPath: '/' });
  });

  it('throws the failure of a sign-in that cannot be redeemed, and leaves the count alone', async () => {
    store.set(AUTH_401_COUNT_KEY, '1');
    const cognito = manager(null, refuse('invalid_grant'));
    await expect(completeSignIn(cognito, CALLBACK)).rejects.toThrow('invalid_grant');
    expect(cognito.calls).toEqual(['signinRedirectCallback', 'getUser']);
    expect(store.get(AUTH_401_COUNT_KEY)).toBe('1');
  });
});

describe('completeSignIn on the redirect’s address loaded a second time', () => {
  it('uses the session the load before left, opens the start page, and leaves the count alone', async () => {
    // The reload after a 401, the browser's reload or its Back button: the code was redeemed already.
    store.set(AUTH_401_COUNT_KEY, '1');
    const held = user();
    const cognito = manager(held, refuse(ALREADY_REDEEMED));
    await expect(completeSignIn(cognito, CALLBACK)).resolves.toEqual({ user: held, returnPath: '/' });
    expect(cognito.calls).toEqual(['signinRedirectCallback', 'getUser']);
    // Nobody signed in again.
    expect(store.get(AUTH_401_COUNT_KEY)).toBe('1');
  });

  it.each([
    ['no session is held', null],
    ['the session that is held has expired', user({ expired: true })],
  ])('throws the failure to the sign-in page when %s', async (_name, held) => {
    store.set(AUTH_401_COUNT_KEY, '1');
    await expect(completeSignIn(manager(held, refuse(ALREADY_REDEEMED)), CALLBACK)).rejects.toThrow(ALREADY_REDEEMED);
    expect(store.get(AUTH_401_COUNT_KEY)).toBe('1');
  });

  it('throws the failure of the redirect, not that of reading the session, when the session cannot be read either', async () => {
    const cognito = {
      getUser: refuse('storage is blocked'),
      signinRedirectCallback: refuse(ALREADY_REDEEMED),
    };
    await expect(completeSignIn<FakeUser>(cognito, CALLBACK)).rejects.toThrow(ALREADY_REDEEMED);
  });

  it('throws the identity provider’s refusal of a sign-in, whatever session is held', async () => {
    // An answer that reports an error is about this sign-in. A session from before does not hide it.
    store.set(AUTH_401_COUNT_KEY, '1');
    const cognito = manager(user(), refuse('access_denied'));
    await expect(completeSignIn(cognito, REFUSED)).rejects.toThrow('access_denied');
    expect(cognito.calls).toEqual(['signinRedirectCallback']);
    await expect(completeSignIn(manager(user(), refuse('access_denied')), { pathname: '/auth/callback', search: '?code=x&error=access_denied&state=abc' })).rejects.toThrow('access_denied');
    expect(store.get(AUTH_401_COUNT_KEY)).toBe('1');
  });
});

describe('the provider (source text of CognitoProvider.tsx)', () => {
  it('starts every page load through completeSignIn, once, with the address of the page', () => {
    expect(providerSrc).toContain("import { completeSignIn, type Startup } from './cognitoStartup';");
    expect(providerSrc).toContain('const startup = () => (startupPromise ??= completeSignIn(manager, window.location));');
    expect(providerSrc.match(/completeSignIn\(/g)).toHaveLength(1);
    // The library's own calls for the page start are made there and nowhere else.
    expect(providerSrc).not.toMatch(/signinRedirectCallback|isSignInCallback/);
    expect(providerSrc.match(/manager\.getUser\(/g)).toBeNull();
  });

  it('removes the count of reloads after a 401 nowhere itself', () => {
    expect(providerSrc).not.toMatch(/authRetry|endAuth401Incident|AUTH_401|safeStorage/);
    const started = providerSrc.slice(providerSrc.indexOf('startup()'), providerSrc.indexOf('.catch('));
    expect(started).toContain('setUser(result.user);');
    expect(started).toContain('setPostSignInPath(result.returnPath);');
    expect(started).not.toMatch(/remove|expired/);
  });
});

/**
 * The same over several page loads, with the API client: each page load is a fresh copy of
 * the client in front of a session storage that survives a reload, a `reload` that is only
 * counted, and an API that answers 401 to every token.
 */
describe('a token the API does not accept, over page loads', () => {
  const LIMIT = 6;
  let reloads: number;
  let profileReads: number;
  /** The manager's own storage: the session a completed sign-in leaves, and the answers it can still redeem. */
  let session: FakeUser | null;
  let redeemable: Set<string>;
  let accepts: boolean;

  const api: AxiosAdapter = async (config) => {
    profileReads += 1;
    const status = accepts ? 200 : 401;
    const response = { data: accepts ? { email: 'a@example.com', role: 'viewer', role_level: 0, can_deploy: false, oid: null, name: null, tenants: [] } : { message: 'Unauthorized' }, status, statusText: '', headers: {}, config };
    if (accepts) return response;
    throw new AxiosError('Request failed with status code 401', 'ERR_BAD_REQUEST', config, null, response);
  };

  /** The library as far as a page start goes: an answer is redeemed once and leaves a session. */
  const library = (search: string) => ({
    getUser: async () => session,
    signinRedirectCallback: async () => {
      const state = new URLSearchParams(search).get('state') ?? '';
      if (!redeemable.delete(state)) throw new Error(ALREADY_REDEEMED);
      session = user({ id_token: `id-token-${state}` });
      return session;
    },
  });

  /** One page load at `address`: the provider's page start, then the profile read when there is a session. */
  async function load(address: { pathname: string; search: string }): Promise<{ page: 'sign-in' | 'portal' | 'profile-gate'; message?: string }> {
    vi.resetModules();
    const client = await import('../../api/client');
    const { registerTokenSource } = await import('../tokenBroker');
    registerTokenSource({ getToken: async (opts) => (session ? `${session.id_token}${opts?.forceRefresh ? '-renewed' : ''}` : null) });
    client.default.defaults.adapter = api;
    let started;
    try {
      started = await completeSignIn(library(address.search), address);
    } catch {
      return { page: 'sign-in' };
    }
    if (!started.user || started.user.expired) return { page: 'sign-in' };
    const failure = (await client.userApi.getCurrentUser().then(() => null, (e: unknown) => e)) as ApiRequestError | null;
    return failure ? { page: 'profile-gate', message: failure.message } : { page: 'portal' };
  }

  /** Loads the page at `address`, and again for as long as the load before asked for a reload. */
  async function browse(address: { pathname: string; search: string }) {
    for (let loads = 1; ; loads += 1) {
      const before = reloads;
      const ended = await load(address);
      if (reloads === before || loads >= LIMIT) return { loads, endless: reloads > before, ...ended };
    }
  }

  beforeEach(() => {
    reloads = 0;
    profileReads = 0;
    session = null;
    redeemable = new Set();
    accepts = false;
    vi.stubGlobal('window', { location: { origin: 'https://portal.example.com', reload: () => void (reloads += 1) } });
  });

  it('reloads once and ends on the sentence for a person who comes back with a session', async () => {
    session = user();
    const ended = await browse(HOME);
    expect(ended).toEqual({ loads: 2, endless: false, page: 'profile-gate', message: AUTH_401_HALT_MESSAGE });
    expect(reloads).toBe(1);
    // Two loads, and in each the profile was asked for once and once more with a renewed token.
    expect(profileReads).toBe(4);
    expect(store.get(AUTH_401_COUNT_KEY)).toBe('1');
  });

  it('ends on the sentence after the first sign-in too: the reload lands on the redirect’s address, and not on the sign-in page', async () => {
    redeemable.add('abc');
    const ended = await browse(CALLBACK);
    // Load 1 redeemed the answer and was refused; load 2 could not redeem it again and used the session of load 1.
    expect(ended).toEqual({ loads: 2, endless: false, page: 'profile-gate', message: AUTH_401_HALT_MESSAGE });
    expect(reloads).toBe(1);
    expect(session?.id_token).toBe('id-token-abc');
  });

  it('starts over for a person who signs out and in again: one more reload, and the sentence again', async () => {
    session = user();
    await browse(HOME);
    expect(reloads).toBe(1);
    // Sign out removes the session; the sign-in that follows comes back with a new answer.
    session = null;
    expect(await load(HOME)).toEqual({ page: 'sign-in' });
    redeemable.add('second');
    const ended = await browse({ pathname: '/auth/callback', search: '?code=another-code&state=second' });
    expect(ended).toEqual({ loads: 2, endless: false, page: 'profile-gate', message: AUTH_401_HALT_MESSAGE });
    expect(reloads).toBe(2);
  });

  it('halts at once when the page is loaded again by hand, at the start page or at the redirect’s address', async () => {
    redeemable.add('abc');
    await browse(CALLBACK);
    for (const address of [CALLBACK, HOME, CALLBACK]) {
      expect(await browse(address)).toEqual({ loads: 1, endless: false, page: 'profile-gate', message: AUTH_401_HALT_MESSAGE });
    }
    expect(reloads).toBe(1);
  });

  it('shows the portal after a sign-in the API accepts, and leaves no count behind: the twin', async () => {
    store.set(AUTH_401_COUNT_KEY, '1');
    accepts = true;
    redeemable.add('abc');
    expect(await browse(CALLBACK)).toEqual({ loads: 1, endless: false, page: 'portal' });
    expect(reloads).toBe(0);
    expect(store.has(AUTH_401_COUNT_KEY)).toBe(false);
  });

  it('leads a session that ended to the sign-in page after its one reload, and the sign-in starts a new count', async () => {
    // The API refuses the session, and the page asks for its one reload.
    session = user();
    const first = await load(HOME);
    expect(first).toEqual({ page: 'profile-gate', message: AUTH_401_RELOAD_MESSAGE });
    expect(reloads).toBe(1);
    // By the reload the session has expired: the provider shows the sign-in page, and no request is sent.
    session = user({ expired: true });
    const reads = profileReads;
    expect(await load(HOME)).toEqual({ page: 'sign-in' });
    expect(profileReads).toBe(reads);
    expect(store.get(AUTH_401_COUNT_KEY)).toBe('1');
    // The person signs in again, and the API accepts the new session.
    accepts = true;
    redeemable.add('next');
    expect(await load({ pathname: '/auth/callback', search: '?code=c&state=next' })).toEqual({ page: 'portal' });
    expect(store.has(AUTH_401_COUNT_KEY)).toBe(false);
    expect(reloads).toBe(1);
  });
});
