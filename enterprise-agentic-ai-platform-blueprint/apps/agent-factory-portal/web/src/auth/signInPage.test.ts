// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import appSrc from '../App.tsx?raw';
import type { RuntimeConfig } from '../config/runtimeConfig';
import { parseRuntimeConfig } from '../config/runtimeConfig';
import { AuthStateContext } from './AuthContext';
import type { AuthState } from './authShape';
import { ORGANIZATION_SIGN_IN_LABEL, signInLabel } from './providerSelection';
import SignInPage from './SignInPage';
import pageSrc from './SignInPage.tsx?raw';

/**
 * The sign-in page as a person is shown it, for each way a deployment signs people in. The
 * page is worded by the configuration the deployment publishes (`/config.json`), so each case
 * starts from a file as the portal stack writes it.
 */
const sources = import.meta.glob('../**/*.{ts,tsx}', { query: '?raw', import: 'default', eager: true }) as Record<string, string>;
const production = Object.entries(sources).filter(([path]) => !path.endsWith('.test.ts'));

const COGNITO = {
  authority: 'https://cognito-idp.eu-west-1.amazonaws.com/eu-west-1_EXAMPLE',
  clientId: 'exampleclientid',
  domain: 'https://example-portal.auth.eu-west-1.amazoncognito.com',
};
const ENTRA = { tenantId: '1a2b3c4d-1111-4222-8333-a1b2c3d4e5f6', clientId: '9f8e7d6c-4444-4555-8666-f6e5d4c3b2a1', apiScope: 'api://example-api/access_as_user' };
const FEATURES = { readOnly: true, governedActions: false };

/** `config.json` of a user pool whose users are its own. */
const LOCAL_FILE = { apiBaseUrl: '/api/v1', environment: 'nonprod', features: FEATURES, authProvider: 'cognito', cognito: COGNITO };
/** `config.json` with the SAML option on: the same file, and the one key more the stack writes. */
const FEDERATED_FILE = { ...LOCAL_FILE, federatedSignIn: true };
const ENTRA_FILE = { apiBaseUrl: '/api/v1', environment: 'nonprod', features: FEATURES, authProvider: 'entra', entra: ENTRA };

function read(file: unknown): RuntimeConfig {
  const result = parseRuntimeConfig(file);
  if ('errors' in result) throw new Error(result.errors.join(' | '));
  return result.config;
}

const SESSION: AuthState = {
  isAuthenticated: false,
  isLoading: false,
  user: null,
  postSignInPath: '/',
  error: null,
  signInRedirect: async () => undefined,
  signOut: () => undefined,
};

/** The page as the application draws it for a configuration: the label is the one `App.tsx` hands it. */
function drawn(file: unknown, session: AuthState = SESSION): string {
  const config = read(file);
  return renderToStaticMarkup(
    createElement(AuthStateContext.Provider, { value: session }, createElement(SignInPage, { environment: config.environment, signInLabel: signInLabel(config) })),
  );
}
const textOf = (markup: string) =>
  markup
    .replace(/<[^>]+>/g, ' ')
    .replace(/&#x27;/g, "'")
    .replace(/&quot;/g, '"')
    .replace(/&amp;/g, '&')
    .replace(/\s+/g, ' ')
    .trim();
const buttons = (markup: string) => [...markup.matchAll(/<button\b[^>]*>([^<]*)<\/button>/g)].map((m) => m[1]);

describe('the sign-in page of a deployment that federates', () => {
  it('words the button for the organization’s sign-in, and names the user pool nowhere on the page', () => {
    const markup = drawn(FEDERATED_FILE);
    expect(buttons(markup)).toEqual([ORGANIZATION_SIGN_IN_LABEL]);
    expect(buttons(markup)).toEqual(['Sign in with your organization’s account']);
    // A workforce user signs in at the organization's identity source: the user pool that passes
    // the person on is named nowhere, and neither is the protocol.
    expect(textOf(markup)).not.toMatch(/Cognito|Amazon|user pool|SAML/i);
    expect(textOf(markup)).toBe('Agent Factory Portal The agent fleet, its tool gateways and the governance catalog. Sign in with your organization’s account Environment: nonprod');
  });

  it('twin: names Amazon Cognito where the person signs in at the user pool, and Microsoft Entra ID where the person signs in there', () => {
    expect(buttons(drawn(LOCAL_FILE))).toEqual(['Sign in with Amazon Cognito']);
    expect(buttons(drawn(ENTRA_FILE))).toEqual(['Sign in with Microsoft Entra ID']);
    // Nothing else of the page differs between the three.
    const rest = (file: unknown) => textOf(drawn(file)).replace(buttons(drawn(file))[0], '<button>');
    expect(rest(FEDERATED_FILE)).toBe(rest(LOCAL_FILE));
    expect(rest(ENTRA_FILE)).toBe(rest(LOCAL_FILE));
  });

  it('tolerates a file without the key: it is then worded for the user pool, as before', () => {
    // A deployment whose stack does not write the key yet, and every value that is not the boolean `true`.
    for (const value of [undefined, false, 'true', null]) {
      expect(buttons(drawn({ ...LOCAL_FILE, federatedSignIn: value }))).toEqual(['Sign in with Amazon Cognito']);
    }
  });

  it('still shows why a sign-in failed, above the button', () => {
    // What the session says of a sign-in that was refused: the identity provider's sentence, or the page's own.
    const refused = drawn(FEDERATED_FILE, { ...SESSION, error: 'Sign-in could not be completed.' });
    expect(refused).toMatch(/<div[^>]*role="alert"[^>]*>Sign-in could not be completed\.<\/div>/);
    expect(refused.indexOf('role="alert"')).toBeLessThan(refused.indexOf('<button'));
    expect(buttons(refused)).toEqual([ORGANIZATION_SIGN_IN_LABEL]);
    // Twin: without a failure the page has no alert.
    expect(drawn(FEDERATED_FILE)).not.toContain('role="alert"');
  });
});

describe('where the wording of the sign-in comes from', () => {
  it('is handed to the page by the application, from the configuration alone', () => {
    expect(appSrc).toContain('<SignInPage environment={config.environment} signInLabel={signInLabel(config)} />');
    expect(appSrc.match(/<SignInPage\b/g)).toHaveLength(1);
    // The page builds no label of its own and asks the provider for none.
    expect(pageSrc).toContain("{loading ? 'Redirecting…' : signInLabel}");
    expect(pageSrc).not.toMatch(/providerLabel|Sign in with/);
  });

  it('leaves no provider with a label of its own: the two providers start the same redirect whatever the page says', () => {
    for (const [path, text] of production) {
      expect({ path, names: /providerLabel/.test(text) }).toEqual({ path, names: false });
    }
    expect(sources['./cognito/CognitoProvider.tsx']).not.toMatch(/federatedSignIn|signInLabel/);
    expect(sources['./entra/EntraProvider.tsx']).not.toMatch(/federatedSignIn|signInLabel/);
  });

  it('names Amazon Cognito to a person in one place only: the label of the button for a user pool with local users', () => {
    // Outside comments. A workforce user is never told of the user pool: a sentence that names
    // it anywhere else would be shown to that person too.
    const uncommented = (text: string) => text.replace(/\/\*[\s\S]*?\*\//g, '').replace(/\/\/.*$/gm, '');
    const naming = production.filter(([, text]) => /Amazon Cognito/.test(uncommented(text))).map(([path]) => path);
    expect(naming).toEqual(['./providerSelection.ts']);
    expect(uncommented(sources['./providerSelection.ts']).match(/Amazon Cognito/g)).toHaveLength(1);
  });
});
