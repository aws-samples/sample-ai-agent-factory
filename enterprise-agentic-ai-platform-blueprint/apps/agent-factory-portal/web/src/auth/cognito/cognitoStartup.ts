// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { endAuth401Incident } from '../../api/authRetry';
import { isSignInCallback, safeReturnPath } from './cognitoConfig';

/** The part of an oidc-client-ts `User` the page start reads. */
export interface StartupUser {
  /** What `signinRedirect` was given as `state`: the in-app path the person asked for. */
  state?: unknown;
  expired?: boolean;
}

/** The part of an oidc-client-ts `UserManager` the page start calls. */
export interface StartupManager<U extends StartupUser> {
  /** The session held in storage, or null. */
  getUser(): Promise<U | null>;
  /** Redeems the authorization response in the address. Rejects when it cannot be redeemed. */
  signinRedirectCallback(): Promise<U | null | undefined>;
}

export interface Startup<U extends StartupUser> {
  user: U | null;
  /** Where the router should go from the callback route. */
  returnPath: string;
}

/**
 * The session a page load starts with.
 *
 * - **The sign-in redirect.** When the address is the redirect back from the identity
 *   provider, its authorization response is redeemed. That is a completed sign-in, a new
 *   session, so the count of reloads after a 401 is removed here, and nowhere else in this
 *   provider: the next 401 that survives a renewed token gets its one reload again.
 * - **Any other page load** takes the session that is in storage and leaves the count alone.
 *   A page load with a session that was already there says nothing about whether the API
 *   accepts it, and one that removed the count would let a 401 that persists reload the page
 *   without end.
 * - **The same address loaded again.** The address stays the redirect's until the profile
 *   has been read, and an authorization code can be redeemed only once. A page that is
 *   loaded again there (the reload after a 401, the browser's reload, or its Back button)
 *   therefore fails to redeem it. If the load before left a session that has not expired,
 *   that session is used and the page opens at the start: nobody signed in again, so the
 *   count is left alone. Without such a session the failure is the sign-in's own and is
 *   thrown to the sign-in page, and so is every answer in which the identity provider
 *   reports an error: that is its refusal of this sign-in, whatever session is held.
 *
 * The address bar is left alone: the router's callback route replaces it with `returnPath`,
 * which also drops the one-time code and state.
 */
export async function completeSignIn<U extends StartupUser>(
  manager: StartupManager<U>,
  address: { pathname: string; search: string },
): Promise<Startup<U>> {
  if (!isSignInCallback(address.pathname, address.search)) {
    return { user: await manager.getUser(), returnPath: '/' };
  }
  let user: U | null;
  try {
    user = (await manager.signinRedirectCallback()) ?? null;
  } catch (failure) {
    const held = carriesCode(address.search) ? await heldSession(manager) : null;
    if (held === null) throw failure;
    return { user: held, returnPath: '/' };
  }
  endAuth401Incident();
  return { user, returnPath: safeReturnPath(user?.state) };
}

/** True for an authorization response with a code and no error: one that was, or can be, redeemed. */
function carriesCode(search: string): boolean {
  const params = new URLSearchParams(search);
  return params.has('code') && !params.has('error');
}

/** The session in storage when it can still be used, else null. Never throws. */
async function heldSession<U extends StartupUser>(manager: StartupManager<U>): Promise<U | null> {
  try {
    const user = await manager.getUser();
    return user && !user.expired ? user : null;
  } catch {
    return null;
  }
}
