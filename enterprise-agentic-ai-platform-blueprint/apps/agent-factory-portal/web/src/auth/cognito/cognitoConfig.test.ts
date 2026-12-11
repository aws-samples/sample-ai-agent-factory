// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { describe, expect, it } from 'vitest';
import {
  buildCognitoLogoutUrl,
  buildCognitoOidcSettings,
  isSignInCallback,
  safeReturnPath,
  sessionUser,
} from './cognitoConfig';
import providerSrc from './CognitoProvider.tsx?raw';

const COGNITO = {
  authority: 'https://cognito-idp.eu-west-1.amazonaws.com/eu-west-1_EXAMPLE',
  clientId: 'example client&id',
  domain: 'https://example-portal.auth.eu-west-1.amazoncognito.com',
  scopes: ['openid', 'email', 'profile'],
};
const ORIGIN = 'https://portal.example.com';

describe('buildCognitoOidcSettings', () => {
  it('requests the authorization code flow against the user pool issuer', () => {
    expect(buildCognitoOidcSettings(COGNITO, ORIGIN)).toEqual({
      authority: COGNITO.authority,
      client_id: COGNITO.clientId,
      redirect_uri: 'https://portal.example.com/auth/callback',
      response_type: 'code',
      scope: 'openid email profile',
      automaticSilentRenew: false,
      loadUserInfo: false,
    });
  });
});

describe('buildCognitoLogoutUrl', () => {
  it('targets the hosted UI /logout endpoint with client_id and logout_uri', () => {
    const url = new URL(buildCognitoLogoutUrl(COGNITO, ORIGIN));
    expect(`${url.origin}${url.pathname}`).toBe('https://example-portal.auth.eu-west-1.amazoncognito.com/logout');
    expect(url.searchParams.get('client_id')).toBe(COGNITO.clientId);
    expect(url.searchParams.get('logout_uri')).toBe('https://portal.example.com/');
    expect([...url.searchParams.keys()]).toEqual(['client_id', 'logout_uri']);
  });

  it('encodes both parameters', () => {
    const url = buildCognitoLogoutUrl(COGNITO, ORIGIN);
    expect(url).toContain('client_id=example+client%26id');
    expect(url).toContain('logout_uri=https%3A%2F%2Fportal.example.com%2F');
  });
});

describe('sessionUser', () => {
  it('takes the address and the name from the ID token, and nothing else', () => {
    expect(sessionUser({ expired: false, profile: { sub: 's-1', email: 'lee@example.com', name: 'Lee Example' } })).toEqual({ username: 'lee@example.com', name: 'Lee Example' });
    expect(sessionUser({ profile: { sub: 's-1', email: 'lee@example.com' } })).toEqual({ username: 'lee@example.com', name: undefined });
    // The token subject and the pool username are opaque identifiers and are never a label.
    expect(sessionUser({ profile: { sub: 's-1', 'cognito:username': 'workforce_lee' } })).toEqual({ username: '', name: undefined });
    expect(sessionUser({ profile: { email: 7, name: {} } })).toEqual({ username: '', name: undefined });
  });

  it('carries no groups: what the token names as groups is not what a person is shown', () => {
    // A federated person's ID token: `cognito:groups` holds the group the user pool keeps for
    // the identity provider, which is no group of the person, and `custom:groups` holds what
    // the identity provider sent. The profile menu shows what the API's profile lists.
    const federated = sessionUser({
      profile: { email: 'dana@example.com', 'cognito:groups': ['eu-west-1_EXAMPLE_workforce'], 'custom:groups': '[1a2b3c4d-1111-4222-8333-a1b2c3d4e5f6]' },
    });
    expect(federated).toEqual({ username: 'dana@example.com', name: undefined });
    expect(Object.keys(federated ?? {}).sort()).toEqual(['name', 'username']);
    // Twin: a user of the user pool itself is read the same way.
    const local = sessionUser({ profile: { email: 'lee@example.com', 'cognito:groups': ['platform-engineering', 'finops'] } });
    expect(Object.keys(local ?? {}).sort()).toEqual(['name', 'username']);
  });

  it('is no user without a session, or with one that has expired', () => {
    expect(sessionUser(null)).toBeNull();
    expect(sessionUser(undefined)).toBeNull();
    expect(sessionUser({ expired: true, profile: { email: 'lee@example.com' } })).toBeNull();
  });

  it('is what the provider hands the pages', () => {
    expect(providerSrc).toContain('const authUser = sessionUser(user);');
    expect(providerSrc).not.toMatch(/groups/);
  });
});

describe('isSignInCallback', () => {
  it('is true only on the callback path with a state and a code or an error', () => {
    expect(isSignInCallback('/auth/callback', '?code=abc&state=xyz')).toBe(true);
    expect(isSignInCallback('/auth/callback', '?error=access_denied&state=xyz')).toBe(true);
    expect(isSignInCallback('/auth/callback', '?code=abc')).toBe(false);
    expect(isSignInCallback('/auth/callback', '')).toBe(false);
    expect(isSignInCallback('/agents', '?code=abc&state=xyz')).toBe(false);
  });
});

describe('safeReturnPath', () => {
  it('keeps an in-app path with its query', () => {
    expect(safeReturnPath('/agents/a-1?tab=cost')).toBe('/agents/a-1?tab=cost');
    expect(safeReturnPath('/')).toBe('/');
  });

  it('falls back to the home page for anything that could leave the origin', () => {
    for (const raw of ['https://evil.example.com/', '//evil.example.com', '/\\evil.example.com', 'agents', '', null, undefined, 7, {}]) {
      expect(safeReturnPath(raw)).toBe('/');
    }
  });

  it('never returns to the callback path itself', () => {
    expect(safeReturnPath('/auth/callback')).toBe('/');
    expect(safeReturnPath('/auth/callback?code=x&state=y')).toBe('/');
  });
});
