// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { describe, expect, it, vi } from 'vitest';
import type { RuntimeConfig } from '../config/runtimeConfig';
import { AUTH_PROVIDER_LABEL, ORGANIZATION_SIGN_IN_LABEL, loadAuthProvider, signInLabel, type AuthProviderComponent } from './providerSelection';

const BASE = { apiBaseUrl: '/api/v1', environment: 'nonprod', features: { readOnly: true, governedActions: false } } as const;
const COGNITO_CONFIG: RuntimeConfig = {
  ...BASE,
  authProvider: 'cognito',
  cognito: { authority: 'https://issuer.example.com/pool', clientId: 'c', domain: 'https://auth.example.com', scopes: ['openid'] },
};
const ENTRA_CONFIG: RuntimeConfig = {
  ...BASE,
  authProvider: 'entra',
  entra: { tenantId: 't', clientId: 'c', apiScope: 'api://example/access_as_user' },
};

function loaders() {
  const CognitoProvider: AuthProviderComponent = () => null;
  const EntraProvider: AuthProviderComponent = () => null;
  const createCognito = vi.fn(() => CognitoProvider);
  const createEntra = vi.fn(() => EntraProvider);
  return {
    CognitoProvider,
    EntraProvider,
    createCognito,
    createEntra,
    table: {
      cognito: vi.fn(async () => ({ createAuthProvider: createCognito })),
      entra: vi.fn(async () => ({ createAuthProvider: createEntra })),
    },
  };
}

describe('loadAuthProvider', () => {
  it('loads only the Cognito module for authProvider "cognito"', async () => {
    const l = loaders();
    expect(await loadAuthProvider(COGNITO_CONFIG, l.table)).toBe(l.CognitoProvider);
    expect(l.table.cognito).toHaveBeenCalledTimes(1);
    expect(l.table.entra).not.toHaveBeenCalled();
    expect(l.createCognito).toHaveBeenCalledWith(COGNITO_CONFIG);
  });

  it('loads only the Entra module for authProvider "entra"', async () => {
    const l = loaders();
    expect(await loadAuthProvider(ENTRA_CONFIG, l.table)).toBe(l.EntraProvider);
    expect(l.table.entra).toHaveBeenCalledTimes(1);
    expect(l.table.cognito).not.toHaveBeenCalled();
    expect(l.createEntra).toHaveBeenCalledWith(ENTRA_CONFIG);
  });

  it('rejects, without loading anything, when the selected block is absent', async () => {
    const l = loaders();
    const broken = { ...BASE, authProvider: 'cognito' } as RuntimeConfig;
    await expect(loadAuthProvider(broken, l.table)).rejects.toThrow('no "cognito" block');
    expect(l.table.cognito).not.toHaveBeenCalled();
    expect(l.table.entra).not.toHaveBeenCalled();
  });

  it('does not fall back to the other provider when it is also configured', async () => {
    const l = loaders();
    const both: RuntimeConfig = { ...ENTRA_CONFIG, cognito: COGNITO_CONFIG.cognito };
    expect(await loadAuthProvider(both, l.table)).toBe(l.EntraProvider);
    expect(l.table.cognito).not.toHaveBeenCalled();
  });

  it('rejects an unsupported provider name', async () => {
    const l = loaders();
    const odd = { ...BASE, authProvider: 'saml', saml: {} } as unknown as RuntimeConfig;
    await expect(loadAuthProvider(odd, l.table)).rejects.toThrow('Unsupported authProvider "saml"');
  });
});

describe('AUTH_PROVIDER_LABEL', () => {
  it('names each provider for the sign-in button', () => {
    expect(AUTH_PROVIDER_LABEL).toEqual({ cognito: 'Amazon Cognito', entra: 'Microsoft Entra ID' });
  });
});

describe('signInLabel', () => {
  it('words the button for the organization’s sign-in when the deployment federates, and names no product', () => {
    // Workforce sign-in over SAML: the person signs in at the organization's identity source
    // and never sees a page of the user pool, so the button does not name the user pool.
    const label = signInLabel({ ...COGNITO_CONFIG, federatedSignIn: true });
    expect(label).toBe('Sign in with your organization’s account');
    expect(label).toBe(ORGANIZATION_SIGN_IN_LABEL);
    expect(label).not.toMatch(/Cognito|Amazon|AWS|SAML|Identity Center|Microsoft|Entra/i);
  });

  it('names the provider where the person signs in at it: a user pool with local users, and Microsoft Entra ID', () => {
    // Twins: without the flag the button is what it was.
    expect(signInLabel(COGNITO_CONFIG)).toBe('Sign in with Amazon Cognito');
    expect(signInLabel(ENTRA_CONFIG)).toBe('Sign in with Microsoft Entra ID');
    // Only the boolean `true` counts, as in the file.
    for (const value of [false, undefined, 'true', 1, null]) {
      expect(signInLabel({ authProvider: 'cognito', federatedSignIn: value as never })).toBe('Sign in with Amazon Cognito');
    }
    // The flag qualifies the user pool. A configuration that carried it beside Entra ID would still name Entra ID.
    expect(signInLabel({ authProvider: 'entra', federatedSignIn: true })).toBe('Sign in with Microsoft Entra ID');
  });

  it('begins every label with "Sign in", which is what a script that drives the page looks for', () => {
    for (const config of [COGNITO_CONFIG, ENTRA_CONFIG, { ...COGNITO_CONFIG, federatedSignIn: true }]) {
      expect(signInLabel(config).startsWith('Sign in with ')).toBe(true);
    }
  });
});
