// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { endAuth401Incident } from '../../api/authRetry';

/** The part of an MSAL `PublicClientApplication` the page start calls. */
export interface RedirectClient {
  /** Idempotent. */
  initialize(): Promise<void>;
  /**
   * The result of the redirect this page load came back from, or null when the page load is
   * not the end of one. Rejects when the answer of the identity provider cannot be used.
   */
  handleRedirectPromise(): Promise<unknown>;
}

/**
 * Starts the library and redeems the redirect back from the identity provider when this page
 * load is one. Answers whether it was.
 *
 * A redirect that was redeemed is a completed sign-in, a new session, so the count of reloads
 * after a 401 is removed here, and nowhere else in this provider: the next 401 that survives
 * a renewed token gets its one reload again.
 *
 * Any other page load leaves the count alone, also when a token for the API can be obtained
 * silently. That the library can produce a token says nothing about whether the API accepts
 * it, and a page start that removed the count would let a 401 that persists reload the page
 * without end.
 */
export async function completeRedirect(client: RedirectClient): Promise<boolean> {
  await client.initialize();
  const result = await client.handleRedirectPromise();
  if (result === null || result === undefined) return false;
  endAuth401Incident();
  return true;
}
