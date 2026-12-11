// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import type { ComponentType, ReactNode } from 'react';
import type { AuthProviderName, RuntimeConfig } from '../config/runtimeConfig';

export type AuthProviderComponent = ComponentType<{ children: ReactNode }>;

export const AUTH_PROVIDER_LABEL: Record<AuthProviderName, string> = {
  cognito: 'Amazon Cognito',
  entra: 'Microsoft Entra ID',
};

/**
 * The sign-in button of a deployment whose people sign in at their organization's own
 * identity source. It names no product: the user pool that passes a person on is nothing a
 * workforce user knows, and which identity source the organization uses, the configuration
 * does not say.
 */
export const ORGANIZATION_SIGN_IN_LABEL = 'Sign in with your organization’s account';

/**
 * What the sign-in button says: where the person signs in. That is the provider by name,
 * except in a deployment that federates (`federatedSignIn`, which qualifies the user pool
 * only): there the person is passed straight on to the organization's identity source and
 * never sees a page of the user pool, so the button is worded for the organization's sign-in.
 * A configuration that does not say so is worded for the provider, as before.
 *
 * Every label begins with "Sign in". The redirect the button starts is the same in each case.
 */
export function signInLabel(config: Pick<RuntimeConfig, 'authProvider' | 'federatedSignIn'>): string {
  if (config.authProvider === 'cognito' && config.federatedSignIn === true) return ORGANIZATION_SIGN_IN_LABEL;
  return `Sign in with ${AUTH_PROVIDER_LABEL[config.authProvider]}`;
}

export interface AuthProviderModule {
  /** Builds the provider component and registers its token source. */
  createAuthProvider: (config: RuntimeConfig) => AuthProviderComponent;
}

type Loaders = Record<AuthProviderName, () => Promise<AuthProviderModule>>;

/**
 * Dynamic imports, so a deployment downloads only the library of the provider it uses and the
 * rest of the application never imports one.
 */
export const DEFAULT_LOADERS: Loaders = {
  cognito: () => import('./cognito/CognitoProvider'),
  entra: () => import('./entra/EntraProvider'),
};

/** Resolves the provider named by `config.authProvider`. Rejects if its block is absent. */
export async function loadAuthProvider(
  config: RuntimeConfig,
  loaders: Loaders = DEFAULT_LOADERS,
): Promise<AuthProviderComponent> {
  const name = config.authProvider;
  if (!config[name]) {
    throw new Error(`authProvider is "${name}" but the configuration has no "${name}" block.`);
  }
  const load = loaders[name];
  if (!load) throw new Error(`Unsupported authProvider "${String(name)}".`);
  const module = await load();
  return module.createAuthProvider(config);
}
