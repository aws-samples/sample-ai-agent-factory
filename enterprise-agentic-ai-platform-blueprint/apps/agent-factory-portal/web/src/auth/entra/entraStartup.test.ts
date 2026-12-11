// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { AxiosError, type AxiosAdapter } from 'axios';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AUTH_401_COUNT_KEY, AUTH_401_HALT_MESSAGE, AUTH_401_RELOAD_MESSAGE } from '../../api/authRetry';
import type { ApiRequestError } from '../../api/client';
import providerSrc from './EntraProvider.tsx?raw';
import { completeRedirect } from './entraStartup';

let store: Map<string, string>;

/** A stand-in for the library's client: what the redirect of this page load gives, and the order of its calls. */
function library(redirect: () => Promise<unknown>, initialize: () => Promise<void> = async () => undefined) {
  const calls: string[] = [];
  return {
    calls,
    initialize: async () => {
      calls.push('initialize');
      return initialize();
    },
    handleRedirectPromise: async () => {
      calls.push('handleRedirectPromise');
      return redirect();
    },
  };
}
/** What the library hands over after a redirect it redeemed. */
const RESULT = { accessToken: 'access-token', account: { username: 'a@example.com' } };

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

describe('completeRedirect', () => {
  it('starts the library before it asks for the redirect', async () => {
    const msal = library(async () => null);
    await completeRedirect(msal);
    expect(msal.calls).toEqual(['initialize', 'handleRedirectPromise']);
  });

  it.each([
    ['null', null],
    ['nothing', undefined],
  ])('leaves the count of reloads after a 401 alone on a page load that is not the end of a redirect (%s)', async (_name, none) => {
    store.set(AUTH_401_COUNT_KEY, '1');
    await expect(completeRedirect(library(async () => none))).resolves.toBe(false);
    // An account that was already there, and a token that can be had silently, say nothing
    // about whether the API accepts the session.
    expect(store.get(AUTH_401_COUNT_KEY)).toBe('1');
  });

  it('removes the count after a redirect was redeemed: a sign-in was completed', async () => {
    store.set(AUTH_401_COUNT_KEY, '1');
    await expect(completeRedirect(library(async () => RESULT))).resolves.toBe(true);
    expect(store.has(AUTH_401_COUNT_KEY)).toBe(false);
  });

  it('removes nothing else from storage', async () => {
    store.set(AUTH_401_COUNT_KEY, '1');
    store.set('msal.account.keys', '[]');
    store.set('afp.agents.myTenants', '1');
    await completeRedirect(library(async () => RESULT));
    expect([...store.keys()].sort()).toEqual(['afp.agents.myTenants', 'msal.account.keys']);
  });

  it('throws the failure of a redirect that cannot be redeemed, and leaves the count alone', async () => {
    store.set(AUTH_401_COUNT_KEY, '1');
    const failing = library(async () => {
      throw new Error('state_mismatch');
    });
    await expect(completeRedirect(failing)).rejects.toThrow('state_mismatch');
    expect(store.get(AUTH_401_COUNT_KEY)).toBe('1');
  });

  it('asks for no redirect when the library cannot start, and leaves the count alone', async () => {
    store.set(AUTH_401_COUNT_KEY, '1');
    const broken = library(
      async () => RESULT,
      async () => {
        throw new Error('crypto_nonexistent');
      },
    );
    await expect(completeRedirect(broken)).rejects.toThrow('crypto_nonexistent');
    expect(broken.calls).toEqual(['initialize']);
    expect(store.get(AUTH_401_COUNT_KEY)).toBe('1');
  });
});

describe('the provider (source text of EntraProvider.tsx)', () => {
  it('starts every page load through completeRedirect, once', () => {
    expect(providerSrc).toContain("import { completeRedirect } from './entraStartup';");
    expect(providerSrc).toContain('const startup = () => (startupPromise ??= completeRedirect(instance));');
    expect(providerSrc.match(/completeRedirect\(/g)).toHaveLength(1);
    expect(providerSrc).toContain('<EntraAuthInner scopes={scopes} startup={startup}>');
    expect(providerSrc).toContain('await startup();');
    // The library's own call for the redirect is made there and nowhere else.
    expect(providerSrc).not.toContain('handleRedirectPromise');
  });

  it('removes the count of reloads after a 401 nowhere itself, also not after a token was obtained silently', () => {
    expect(providerSrc).not.toMatch(/authRetry|endAuth401Incident|AUTH_401|safeStorage/);
    const confirm = providerSrc.slice(providerSrc.indexOf('const confirmToken = useCallback('), providerSrc.indexOf('useEffect('));
    expect(confirm).toContain('await instance.acquireTokenSilent({ scopes, account });');
    expect(confirm).not.toMatch(/remove|endAuth/);
  });

  it('still shows the sign-in failure and stops loading, as before', () => {
    const effect = providerSrc.slice(providerSrc.indexOf('useEffect('), providerSrc.indexOf('const signInRedirect'));
    expect(effect).toContain("if (!cancelled) setError('Sign-in could not be completed.');");
    expect(effect).toContain('if (account) await confirmToken();');
    expect(effect).toContain('setIsLoading(false);');
    expect(effect).toContain('}, [startup, account, confirmToken]);');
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
  /** The library's own state: whether it holds an account, and the redirect answer waiting to be redeemed. */
  let account: boolean;
  let pending: unknown;
  let accepts: boolean;

  const api: AxiosAdapter = async (config) => {
    profileReads += 1;
    const status = accepts ? 200 : 401;
    const response = { data: accepts ? { email: 'a@example.com', role: 'viewer', role_level: 0, can_deploy: false, oid: null, name: null, tenants: [] } : { message: 'Unauthorized' }, status, statusText: '', headers: {}, config };
    if (accepts) return response;
    throw new AxiosError('Request failed with status code 401', 'ERR_BAD_REQUEST', config, null, response);
  };

  /** The library as far as a page start goes: a redirect answer is redeemed once and leaves an account. */
  const msal = () => ({
    initialize: async () => undefined,
    handleRedirectPromise: async () => {
      const result = pending;
      pending = null;
      if (result) account = true;
      return result;
    },
  });

  /** One page load: the provider's page start, then the profile read when there is an account. */
  async function load(): Promise<{ page: 'sign-in' | 'portal' | 'profile-gate'; message?: string }> {
    vi.resetModules();
    const client = await import('../../api/client');
    const { registerTokenSource } = await import('../tokenBroker');
    // A token for the API can always be had silently while there is an account.
    registerTokenSource({ getToken: async (opts) => (account ? `access-token${opts?.forceRefresh ? '-renewed' : ''}` : null) });
    client.default.defaults.adapter = api;
    await completeRedirect(msal());
    if (!account) return { page: 'sign-in' };
    const failure = (await client.userApi.getCurrentUser().then(() => null, (e: unknown) => e)) as ApiRequestError | null;
    return failure ? { page: 'profile-gate', message: failure.message } : { page: 'portal' };
  }

  /** Loads the page, and again for as long as the load before asked for a reload. */
  async function browse() {
    for (let loads = 1; ; loads += 1) {
      const before = reloads;
      const ended = await load();
      if (reloads === before || loads >= LIMIT) return { loads, endless: reloads > before, ...ended };
    }
  }

  beforeEach(() => {
    reloads = 0;
    profileReads = 0;
    account = false;
    pending = null;
    accepts = false;
    vi.stubGlobal('window', { location: { origin: 'https://portal.example.com', reload: () => void (reloads += 1) } });
  });

  it('reloads once and ends on the sentence for a person who comes back with an account', async () => {
    account = true;
    expect(await browse()).toEqual({ loads: 2, endless: false, page: 'profile-gate', message: AUTH_401_HALT_MESSAGE });
    expect(reloads).toBe(1);
    // Two loads, and in each the profile was asked for once and once more with a renewed token.
    expect(profileReads).toBe(4);
    expect(store.get(AUTH_401_COUNT_KEY)).toBe('1');
  });

  it('reloads once and ends on the sentence after a sign-in too', async () => {
    pending = RESULT;
    expect(await browse()).toEqual({ loads: 2, endless: false, page: 'profile-gate', message: AUTH_401_HALT_MESSAGE });
    expect(reloads).toBe(1);
  });

  it('starts over for a person who signs out and in again: one more reload, and the sentence again', async () => {
    account = true;
    await browse();
    account = false;
    expect(await load()).toEqual({ page: 'sign-in' });
    pending = RESULT;
    expect(await browse()).toEqual({ loads: 2, endless: false, page: 'profile-gate', message: AUTH_401_HALT_MESSAGE });
    expect(reloads).toBe(2);
  });

  it('halts at once when the page is loaded again by hand', async () => {
    account = true;
    await browse();
    for (let again = 0; again < 3; again += 1) {
      expect(await browse()).toEqual({ loads: 1, endless: false, page: 'profile-gate', message: AUTH_401_HALT_MESSAGE });
    }
    expect(reloads).toBe(1);
  });

  it('shows the portal after a sign-in the API accepts, and leaves no count behind: the twin', async () => {
    store.set(AUTH_401_COUNT_KEY, '1');
    accepts = true;
    pending = RESULT;
    expect(await browse()).toEqual({ loads: 1, endless: false, page: 'portal' });
    expect(reloads).toBe(0);
    expect(store.has(AUTH_401_COUNT_KEY)).toBe(false);
  });

  it('gives a session that needs a new sign-in its one reload, and the sign-in starts a new count', async () => {
    account = true;
    expect(await load()).toEqual({ page: 'profile-gate', message: AUTH_401_RELOAD_MESSAGE });
    expect(reloads).toBe(1);
    // The reload finds that the library needs the person again; they come back from the redirect, and the API accepts the new session.
    accepts = true;
    pending = RESULT;
    expect(await load()).toEqual({ page: 'portal' });
    expect(store.has(AUTH_401_COUNT_KEY)).toBe(false);
    expect(reloads).toBe(1);
  });
});
