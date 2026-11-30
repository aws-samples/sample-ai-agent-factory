// SPDX-License-Identifier: Apache-2.0
// Derived from Agentic Governance Platform (Apache-2.0); modified for the Agent Factory Portal.
import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  AUTH_401_COUNT_KEY,
  AUTH_401_HALT_MESSAGE,
  AUTH_401_RELOAD_MESSAGE,
  clearsAuth401Suspicion,
  coalesceAsync,
  countAfter401,
  decide401,
  endAuth401Incident,
  readAttempts,
  safeStorage,
} from './authRetry';

describe('decide401', () => {
  it('reloads on the first 401 of an incident and halts on the second', () => {
    expect(decide401(0)).toBe('reload');
    expect(decide401(1)).toBe('halt');
    expect(decide401(7)).toBe('halt');
  });

  it('answers for any number', () => {
    for (const n of [-1, Number.NaN, Number.POSITIVE_INFINITY, 0.5]) {
      expect(['reload', 'halt']).toContain(decide401(n));
    }
    expect(decide401(Number.NaN)).toBe('reload');
  });
});

describe('readAttempts', () => {
  it('reads a stored counter, tolerating padding and fractions', () => {
    expect(readAttempts('1')).toBe(1);
    expect(readAttempts(' 2 ')).toBe(2);
    expect(readAttempts('1.9')).toBe(1);
  });

  it('treats anything unreadable as zero', () => {
    for (const v of [null, undefined, '', 'abc', '-3', 'NaN', 'Infinity']) {
      expect(readAttempts(v)).toBe(0);
    }
  });

  it('composes with decide401', () => {
    expect(decide401(readAttempts(null))).toBe('reload');
    expect(decide401(readAttempts('1'))).toBe('halt');
  });
});

describe('countAfter401', () => {
  it('counts the reload before it happens, so the page load it starts knows where it came from', () => {
    expect(countAfter401('reload', 0)).toBe(1);
    // What is stored for the next page load decides a halt there.
    expect(decide401(readAttempts(String(countAfter401('reload', 0))))).toBe('halt');
  });

  it('leaves the count as it was found at a halt: it is written back, never raised and never dropped', () => {
    expect(countAfter401('halt', 1)).toBe(1);
    expect(countAfter401('halt', 3)).toBe(3);
    // So the page load after a halt halts too, without a reload of its own.
    expect(decide401(readAttempts(String(countAfter401('halt', 1))))).toBe('halt');
  });
});

describe('coalesceAsync', () => {
  it('runs once for a burst of concurrent callers', async () => {
    const fn = vi.fn(async () => 'token');
    const shared = coalesceAsync(fn);
    expect(await Promise.all([shared(), shared(), shared()])).toEqual(['token', 'token', 'token']);
    expect(fn).toHaveBeenCalledTimes(1);
  });

  it('runs again once the in-flight call has settled', async () => {
    const fn = vi.fn(async () => 'token');
    const shared = coalesceAsync(fn);
    await shared();
    await shared();
    expect(fn).toHaveBeenCalledTimes(2);
  });

  it('clears the slot after a rejection, and shares the rejection across the burst', async () => {
    const fn = vi.fn().mockRejectedValueOnce(new Error('boom')).mockResolvedValueOnce('ok');
    const shared = coalesceAsync(fn as () => Promise<string>);
    const burst = await Promise.allSettled([shared(), shared()]);
    expect(burst.map((r) => r.status)).toEqual(['rejected', 'rejected']);
    expect(fn).toHaveBeenCalledTimes(1);
    expect(await shared()).toBe('ok');
  });
});

describe('the messages', () => {
  it('uses the portal key, not a shared or legacy one', () => {
    expect(AUTH_401_COUNT_KEY).toBe('afp.auth.401count');
  });

  it('tells an expired session to sign in again', () => {
    expect(AUTH_401_RELOAD_MESSAGE).toBe('Session expired. Please sign in again.');
  });

  it('says at the halt that the session could not be verified, what was tried and what to do next', () => {
    expect(AUTH_401_HALT_MESSAGE).toBe(
      'Your session could not be verified. The API did not accept it, and neither renewing the token nor ' +
        'reloading the page helped. Sign out and sign in again. If that does not help either, ask an ' +
        'administrator to check the sign-in configuration: the token audience, the requested scope, and the ' +
        'app client or app registration the API trusts.',
    );
  });

  it('names no single cause at the halt: a session that cannot be renewed ends there too', () => {
    // The page cannot tell an expired session from a token the API rejects, so it does not
    // say that signing in again is useless, and it does not blame the deployment first.
    expect(AUTH_401_HALT_MESSAGE).not.toMatch(/not working for this deployment/i);
    expect(AUTH_401_HALT_MESSAGE).not.toMatch(/signing in\s+again will not/i);
    expect(AUTH_401_HALT_MESSAGE.indexOf('Sign out and sign in again.')).toBeLessThan(AUTH_401_HALT_MESSAGE.indexOf('ask an administrator'));
  });

  it('still tells an administrator what to check, and leaks no token, id or URL', () => {
    expect(AUTH_401_HALT_MESSAGE).toMatch(/sign-in configuration/);
    expect(AUTH_401_HALT_MESSAGE).toMatch(/audience/);
    expect(AUTH_401_HALT_MESSAGE).not.toMatch(/https?:\/\//);
    expect(AUTH_401_HALT_MESSAGE).not.toMatch(/[0-9a-f]{8}-[0-9a-f]{4}/i);
  });
});

describe('clearsAuth401Suspicion', () => {
  it('accepts only a non-empty Authorization header', () => {
    expect(clearsAuth401Suspicion('Bearer abc', false)).toBe(true);
    for (const v of [undefined, null, '', '   ', 0, {}, ['Bearer abc']]) {
      expect(clearsAuth401Suspicion(v, false)).toBe(false);
    }
  });

  it('never accepts the answer of the profile read, with a token or without', () => {
    // The profile read succeeds in every page load, also where every other route answers 401.
    expect(clearsAuth401Suspicion('Bearer abc', true)).toBe(false);
    for (const v of [undefined, null, '', '   ', 0, {}]) {
      expect(clearsAuth401Suspicion(v, true)).toBe(false);
    }
  });
});

describe('safeStorage', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('never throws when there is no storage at all', () => {
    expect(typeof sessionStorage).toBe('undefined');
    expect(safeStorage.read('k')).toBeNull();
    expect(() => safeStorage.write('k', 'v')).not.toThrow();
    expect(() => safeStorage.remove('k')).not.toThrow();
  });

  it('round-trips through a working storage', () => {
    const store = new Map<string, string>();
    vi.stubGlobal('sessionStorage', {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => void store.set(k, v),
      removeItem: (k: string) => void store.delete(k),
    });
    safeStorage.write('k', '1');
    expect(safeStorage.read('k')).toBe('1');
    safeStorage.remove('k');
    expect(safeStorage.read('k')).toBeNull();
  });

  it('never throws when storage throws', () => {
    const blocked = () => {
      throw new Error('SecurityError');
    };
    vi.stubGlobal('sessionStorage', { getItem: blocked, setItem: blocked, removeItem: blocked });
    expect(safeStorage.read('k')).toBeNull();
    expect(() => safeStorage.write('k', 'v')).not.toThrow();
    expect(() => safeStorage.remove('k')).not.toThrow();
  });
});

describe('endAuth401Incident', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('removes the 401 count and nothing else', () => {
    const store = new Map<string, string>([
      [AUTH_401_COUNT_KEY, '1'],
      ['oidc.user:example', '{}'],
    ]);
    vi.stubGlobal('sessionStorage', {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => void store.set(k, v),
      removeItem: (k: string) => void store.delete(k),
    });
    endAuth401Incident();
    expect([...store.keys()]).toEqual(['oidc.user:example']);
    // The twin: with no count there is nothing to remove, and nothing is written.
    endAuth401Incident();
    expect([...store.keys()]).toEqual(['oidc.user:example']);
  });

  it('never throws without storage, or when storage throws', () => {
    expect(() => endAuth401Incident()).not.toThrow();
    const blocked = () => {
      throw new Error('SecurityError');
    };
    vi.stubGlobal('sessionStorage', { getItem: blocked, setItem: blocked, removeItem: blocked });
    expect(() => endAuth401Incident()).not.toThrow();
  });
});
