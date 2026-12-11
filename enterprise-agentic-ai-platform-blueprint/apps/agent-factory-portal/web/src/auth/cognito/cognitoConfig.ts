// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import type { CognitoConfig } from '../../config/runtimeConfig';
import { AUTH_CALLBACK_PATH, type AuthUser } from '../authShape';

/** The subset of oidc-client-ts settings the portal sets. Kept pure so it can be unit tested. */
export interface CognitoOidcSettings {
  authority: string;
  client_id: string;
  redirect_uri: string;
  response_type: 'code';
  scope: string;
  automaticSilentRenew: boolean;
  loadUserInfo: boolean;
}

/**
 * Authorization code flow with PKCE (the library's default for `response_type: 'code'`)
 * against the user pool's OIDC issuer. Renewal is driven by the token source on demand rather
 * than by a timer, so an idle tab makes no background calls.
 */
export function buildCognitoOidcSettings(cognito: CognitoConfig, origin: string): CognitoOidcSettings {
  return {
    authority: cognito.authority,
    client_id: cognito.clientId,
    redirect_uri: `${origin}${AUTH_CALLBACK_PATH}`,
    response_type: 'code',
    scope: cognito.scopes.join(' '),
    automaticSilentRenew: false,
    loadUserInfo: false,
  };
}

/**
 * Cognito does not publish an `end_session_endpoint`, so sign-out goes to the hosted UI's
 * `/logout` endpoint. `logout_uri` must be registered as a sign-out URL on the app client.
 */
export function buildCognitoLogoutUrl(cognito: CognitoConfig, origin: string): string {
  const params = new URLSearchParams({ client_id: cognito.clientId, logout_uri: `${origin}/` });
  return `${cognito.domain}/logout?${params.toString()}`;
}

/**
 * What the portal shows of a session: the address and the name of the ID token, and nothing
 * else of it. Null without a session, and for one that has expired.
 *
 * The groups of the token are not read. For a person who signs in through the organization's
 * identity source, `cognito:groups` holds the group the user pool keeps for that identity
 * provider (`<user pool id>_<provider name>`), which every such person is in and which is no
 * group of the person, and the groups the identity provider sent are in another claim
 * (`custom:groups`). The API reads both on the token it has verified and says which groups
 * are the person's (`GET /users/me`, `groups`): the profile menu shows those.
 */
export function sessionUser(user: { expired?: boolean; profile: object } | null | undefined): AuthUser | null {
  if (!user || user.expired) return null;
  const profile = user.profile as Record<string, unknown>;
  const email = typeof profile.email === 'string' ? profile.email : undefined;
  return {
    // The token subject and the pool username are opaque identifiers and are never displayed.
    username: email ?? '',
    name: typeof profile.name === 'string' ? profile.name : undefined,
  };
}

/**
 * Where to land after sign-in: the in-app path the user asked for. Only a same-origin path is
 * accepted, so a crafted value cannot turn the sign-in redirect into an open redirect.
 */
export function safeReturnPath(raw: unknown): string {
  if (typeof raw !== 'string') return '/';
  if (!raw.startsWith('/') || raw.startsWith('//') || raw.includes('\\')) return '/';
  if (raw === AUTH_CALLBACK_PATH || raw.startsWith(`${AUTH_CALLBACK_PATH}?`)) return '/';
  return raw;
}

/** True when the current URL is the sign-in redirect carrying an authorization response. */
export function isSignInCallback(pathname: string, search: string): boolean {
  if (pathname !== AUTH_CALLBACK_PATH) return false;
  const params = new URLSearchParams(search);
  return params.has('state') && (params.has('code') || params.has('error'));
}
