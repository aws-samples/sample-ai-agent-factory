// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import type { AuthProviderName } from '../config/runtimeConfig';

/**
 * The `X-Portal-Caller` request header.
 *
 * When the API is served behind the portal's own distribution, the firewall in front of it
 * limits requests per caller, and it can only count by a header: it runs before anything that
 * could read the token. The header therefore names the subject of the bearer token sent with
 * the same request. It is a label, not a credential. The API's gateway compares it with the
 * verified token and refuses a request whose header names somebody else, so a forged value
 * gains nothing.
 *
 * Nothing here verifies a token. The payload is only read, to copy one claim.
 */
export const CALLER_HEADER = 'X-Portal-Caller';

/** The claim that names the caller, per provider. The API uses the same table. */
export const SUBJECT_CLAIM: Record<AuthProviderName, string> = { cognito: 'sub', entra: 'oid' };

/** Longer than any subject either provider issues. A longer value is not sent. */
export const MAX_SUBJECT_LENGTH = 256;

/** Visible ASCII without spaces: what a header value can carry unchanged. */
const HEADER_SAFE = /^[\x21-\x7e]+$/;

function decodePayload(token: string): unknown {
  const parts = token.split('.');
  if (parts.length !== 3 || parts[1] === '') return undefined;
  const base64 = parts[1].replace(/-/g, '+').replace(/_/g, '/');
  const padded = base64 + '='.repeat((4 - (base64.length % 4)) % 4);
  try {
    const bytes = Uint8Array.from(atob(padded), (c) => c.charCodeAt(0));
    return JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(bytes));
  } catch {
    return undefined;
  }
}

/**
 * The subject claim of a token for the configured provider, or `null` when it cannot be read:
 * no token, no provider, a token that is not three base64url parts, a payload that is not a
 * JSON object, a claim that is missing, not a string, too long, or not plain header text.
 * Never throws.
 */
export function subjectOf(
  token: string | null | undefined,
  provider: AuthProviderName | null | undefined,
): string | null {
  if (typeof token !== 'string' || !provider) return null;
  const claim = SUBJECT_CLAIM[provider];
  if (!claim) return null;
  const payload = decodePayload(token);
  if (typeof payload !== 'object' || payload === null || Array.isArray(payload)) return null;
  const subject = (payload as Record<string, unknown>)[claim];
  if (typeof subject !== 'string') return null;
  if (subject.length > MAX_SUBJECT_LENGTH || !HEADER_SAFE.test(subject)) return null;
  return subject;
}

/**
 * Whether a request goes to the page's own origin. `target` is the API base, or the request
 * URL when that is absolute. A path such as `/api/v1` is same-origin wherever the page is
 * served; an absolute URL is same-origin only when it equals the page's origin.
 *
 * The caller header is sent only to a same-origin API. An API reached directly on another
 * origin (a deployment made before the API moved behind the distribution) has no use for the
 * header, and its CORS configuration does not allow it, so sending it would fail the
 * preflight and with it every request.
 */
export function isSameOriginTarget(target: string | null | undefined, pageOrigin: string | null | undefined): boolean {
  if (typeof target !== 'string' || target === '') return false;
  if (target.startsWith('/')) return !target.startsWith('//');
  if (!pageOrigin) return false;
  try {
    return new URL(target).origin === pageOrigin;
  } catch {
    return false;
  }
}
