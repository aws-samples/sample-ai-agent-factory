// SPDX-License-Identifier: Apache-2.0
// Derived from Agentic Governance Platform (Apache-2.0); modified for the Agent Factory Portal.

/**
 * What the session itself says of the person: an address and a name, for the label of the
 * person where the API's profile (`GET /users/me`) has neither. Nothing else of a token is
 * displayed. The role, the tenants and the groups a person is shown are the profile's: a
 * token can name a group that the API does not count as one of the person's.
 */
export interface AuthUser {
  username: string;
  name?: string;
}

/**
 * What an authentication provider exposes through `useAuth()`.
 *
 * The portal never manages credentials itself: sign-in and sign-out are redirects to the
 * configured identity provider. Tokens are not part of this shape; API calls obtain them from
 * `tokenBroker.ts`. How the sign-in page is worded is not part of it either: that follows
 * from the configuration (`signInLabel` in `providerSelection.ts`).
 */
export interface AuthState {
  isAuthenticated: boolean;
  isLoading: boolean;
  user: AuthUser | null;
  /** The in-app path to open after the sign-in redirect: the page the user asked for, or `/`. */
  postSignInPath: string;
  /** A sign-in or session error worth showing on the sign-in page. */
  error: string | null;
  /** Starts the hosted sign-in redirect. */
  signInRedirect: () => Promise<void>;
  /** Clears the local session and redirects to the provider's sign-out endpoint. */
  signOut: () => void;
}

/** Path both providers use as the redirect target after sign-in. */
export const AUTH_CALLBACK_PATH = '/auth/callback';
