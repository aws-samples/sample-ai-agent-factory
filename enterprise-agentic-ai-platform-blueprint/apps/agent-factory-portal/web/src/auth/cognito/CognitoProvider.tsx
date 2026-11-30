// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { useCallback, useEffect, useState } from 'react';
import type { ReactNode } from 'react';
import { UserManager, WebStorageStateStore, type User } from 'oidc-client-ts';
import type { CognitoConfig, RuntimeConfig } from '../../config/runtimeConfig';
import { AuthStateContext } from '../AuthContext';
import type { AuthState, AuthUser } from '../authShape';
import { AUTH_PROVIDER_LABEL, type AuthProviderComponent } from '../providerSelection';
import { registerTokenSource } from '../tokenBroker';
import { buildCognitoLogoutUrl, buildCognitoOidcSettings, cognitoGroups, safeReturnPath } from './cognitoConfig';
import { completeSignIn, type Startup } from './cognitoStartup';
import { createCognitoTokenSource } from './cognitoTokenSource';

function toAuthUser(user: User | null): AuthUser | null {
  if (!user || user.expired) return null;
  const profile = user.profile as Record<string, unknown>;
  const email = typeof profile.email === 'string' ? profile.email : undefined;
  return {
    // The token subject and the pool username are opaque identifiers and are never displayed.
    username: email ?? '',
    name: typeof profile.name === 'string' ? profile.name : undefined,
    groups: cognitoGroups(profile),
  };
}

function CognitoAuthProvider({
  manager,
  cognito,
  startup,
  children,
}: {
  manager: UserManager;
  cognito: CognitoConfig;
  /** Shared across renders and remounts: an authorization code can be redeemed only once. */
  startup: () => Promise<Startup<User>>;
  children: ReactNode;
}) {
  const [user, setUser] = useState<User | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [postSignInPath, setPostSignInPath] = useState('/');

  useEffect(() => {
    let cancelled = false;
    startup()
      .then((result) => {
        if (cancelled) return;
        // What a session that is found here means for the count of reloads after a 401 is
        // decided where the session is made or found (`completeSignIn`), not here.
        setUser(result.user);
        setPostSignInPath(result.returnPath);
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        setUser(null);
        setError(err instanceof Error ? err.message : 'Sign-in could not be completed.');
      })
      .finally(() => {
        if (!cancelled) setIsLoading(false);
      });
    const onLoaded = (loaded: User) => setUser(loaded);
    const onUnloaded = () => setUser(null);
    manager.events.addUserLoaded(onLoaded);
    manager.events.addUserUnloaded(onUnloaded);
    return () => {
      cancelled = true;
      manager.events.removeUserLoaded(onLoaded);
      manager.events.removeUserUnloaded(onUnloaded);
    };
  }, [manager, startup]);

  const signInRedirect = useCallback(async () => {
    setError(null);
    const { pathname, search } = window.location;
    await manager.signinRedirect({ state: safeReturnPath(`${pathname}${search}`) });
  }, [manager]);

  const signOut = useCallback(() => {
    void (async () => {
      try {
        await manager.removeUser();
      } finally {
        window.location.assign(buildCognitoLogoutUrl(cognito, window.location.origin));
      }
    })();
  }, [manager, cognito]);

  const authUser = toAuthUser(user);
  const value: AuthState = {
    isAuthenticated: authUser !== null,
    isLoading,
    user: authUser,
    providerLabel: AUTH_PROVIDER_LABEL.cognito,
    postSignInPath,
    error,
    signInRedirect,
    signOut,
  };
  return <AuthStateContext.Provider value={value}>{children}</AuthStateContext.Provider>;
}

export function createAuthProvider(config: RuntimeConfig): AuthProviderComponent {
  const cognito = config.cognito;
  if (!cognito) throw new Error('The configuration has no "cognito" block.');
  const manager = new UserManager({
    ...buildCognitoOidcSettings(cognito, window.location.origin),
    // Session storage: the session ends with the tab and is not shared across tabs.
    userStore: new WebStorageStateStore({ store: window.sessionStorage }),
  });
  registerTokenSource(createCognitoTokenSource(manager));
  let startupPromise: Promise<Startup<User>> | null = null;
  const startup = () => (startupPromise ??= completeSignIn(manager, window.location));
  return function CognitoProvider({ children }: { children: ReactNode }) {
    return (
      <CognitoAuthProvider manager={manager} cognito={cognito} startup={startup}>
        {children}
      </CognitoAuthProvider>
    );
  };
}
