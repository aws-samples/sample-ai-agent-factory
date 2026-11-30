// SPDX-License-Identifier: Apache-2.0
// Derived from Agentic Governance Platform (Apache-2.0); modified for the Agent Factory Portal.

/**
 * Pure helpers behind the HTTP client's handling of 401 responses. Kept free of DOM and network
 * access so they can be unit tested.
 *
 * The policy: an expired token is renewed and the request retried once. If the retry is also
 * refused the page reloads once, so that the sign-in provider can start over. A 401 that
 * survives in the page load that this reload started is reported, and the page is not
 * reloaded a second time.
 *
 * What remembers the reload is a count in session storage, written before the reload. It is
 * removed in two ways only, and both mean that the session is accepted again:
 *
 * - a sign-in was completed: the sign-in provider removes the count after the redirect back
 *   from the identity provider, and at no other page start (`endAuth401Incident`);
 * - a request with a token succeeded on another route than the profile read, in a page load
 *   that has had no surviving 401 (`clearsAuth401Suspicion`).
 *
 * A page start with a session that was already there removes nothing, and neither does a
 * successful profile read: both happen in every page load, also in one where every other
 * request is refused, and the page would then reload without end.
 */

/** Session-storage key counting reloads caused by a 401 in the current incident. */
export const AUTH_401_COUNT_KEY = 'afp.auth.401count';

export const AUTH_401_RELOAD_MESSAGE = 'Session expired. Please sign in again.';

/**
 * Said for a 401 that came back after the one reload. It names no single cause, because the
 * page cannot tell them apart: a session that can no longer be renewed, a token the API does
 * not accept, or a deployment that does not pass the request on as the API expects it. So it
 * says what was tried, what the person can do, and what an administrator checks.
 */
export const AUTH_401_HALT_MESSAGE =
  'Your session could not be verified. The API did not accept it, and neither renewing the ' +
  'token nor reloading the page helped. Sign out and sign in again. If that does not help ' +
  'either, ask an administrator to check the sign-in configuration: the token audience, the ' +
  'requested scope, and the app client or app registration the API trusts.';

/** Normalises the stored counter. Anything unreadable counts as zero attempts. */
export function readAttempts(stored: string | null | undefined): number {
  const parsed = Number((stored ?? '').trim());
  return Number.isFinite(parsed) && parsed > 0 ? Math.floor(parsed) : 0;
}

/** One reload per incident, then stop. Total: any number is answered. */
export function decide401(attempts: number): 'reload' | 'halt' {
  return attempts >= 1 ? 'halt' : 'reload';
}

/**
 * The count to leave in storage once a 401 has been decided. Before the reload it is one
 * more, so that the page load the reload starts knows where it came from. At a halt it is
 * the count that was found, written back: a request of another route that succeeded in
 * between has removed it, and the next page load must still find it.
 */
export function countAfter401(decision: 'reload' | 'halt', attempts: number): number {
  return decision === 'reload' ? attempts + 1 : attempts;
}

/** Wraps an async function so concurrent callers share one in-flight invocation. */
export function coalesceAsync<T>(fn: () => Promise<T>): () => Promise<T> {
  let inFlight: Promise<T> | null = null;
  return () => {
    if (!inFlight) {
      inFlight = fn().finally(() => {
        inFlight = null;
      });
    }
    return inFlight;
  };
}

/**
 * Whether a successful answer shows that the session is accepted again, so that the 401
 * count is removed. Only an answer to a request that carried a bearer token does, and never
 * the answer of the profile read (`profileRead`).
 *
 * The profile read succeeds at the start of every page load, also where every other route
 * answers 401: a deployment that does not forward the caller header, or a profile without a
 * caller key behind a gateway that asks for one. If it removed the count, the 401 that
 * follows would find none and reload the page, every time.
 */
export function clearsAuth401Suspicion(authorizationHeader: unknown, profileRead: boolean): boolean {
  if (profileRead) return false;
  return typeof authorizationHeader === 'string' && authorizationHeader.trim().length > 0;
}

/** Session storage that never throws (private browsing, blocked storage, no DOM). */
export const safeStorage = {
  read(key: string): string | null {
    if (typeof sessionStorage === 'undefined') return null;
    try {
      return sessionStorage.getItem(key);
    } catch {
      return null;
    }
  },

  write(key: string, value: string): void {
    if (typeof sessionStorage === 'undefined') return;
    try {
      sessionStorage.setItem(key, value);
    } catch {
      // Storage is unavailable; the counter degrades to "no attempts recorded".
    }
  },

  remove(key: string): void {
    if (typeof sessionStorage === 'undefined') return;
    try {
      sessionStorage.removeItem(key);
    } catch {
      // Nothing to clear.
    }
  },
};

/**
 * Ends the incident: removes the 401 count, so that the next 401 that survives a renewed
 * token gets its one reload again.
 *
 * Called from three places and no other: the API client, for an answer that
 * `clearsAuth401Suspicion` accepts, and each of the two sign-in providers, after it has
 * completed a sign-in redirect.
 */
export function endAuth401Incident(): void {
  safeStorage.remove(AUTH_401_COUNT_KEY);
}
