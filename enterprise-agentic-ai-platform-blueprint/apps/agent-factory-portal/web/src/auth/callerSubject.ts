// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0

/**
 * The `X-Portal-Caller` request header: its name, and where it may be sent.
 *
 * When the API is served behind the portal's own distribution, the firewall in front of it
 * limits requests per person, and it can only count by a header: it runs before anything that
 * could read the token. The header carries the caller key, a value the API hands to the
 * signed-in person with their profile (`caller_key` of `GET /users/me`, see
 * `src/api/callerKey.ts`). The API's gateway recomputes the key from the verified token and
 * refuses a request whose header differs.
 *
 * The header does not carry the token's subject, and nothing in the front end reads a token's
 * payload. (The file keeps the name it had when the header was the subject: the portal stack's
 * conformance test reads the header name from this path.)
 */
export const CALLER_HEADER = 'X-Portal-Caller';

/** Stands in for the page's origin when it is not known, to resolve a path the way a browser does. */
const ANY_ORIGIN = 'https://page.invalid';

/**
 * Whether a request goes to the page's own origin. `target` is the API base, or the request
 * URL when that is absolute. A path such as `/api/v1` is same-origin wherever the page is
 * served; an absolute URL is same-origin only when it equals the page's origin.
 *
 * A path is resolved as the browser will resolve it, so that a value that only looks like a
 * path is not taken for one: `//host/...` names another host, and so do `/\host/...` and a
 * path with a tab or a line break before its second slash.
 *
 * The caller header is sent only to a same-origin API. An API reached directly on another
 * origin (a deployment made before the API moved behind the distribution) has no use for the
 * header, and its CORS configuration does not allow it, so sending it would fail the
 * preflight and with it every request. The key is also not something to hand to another
 * origin: whoever holds a person's key can use up that person's request allowance.
 */
export function isSameOriginTarget(target: string | null | undefined, pageOrigin: string | null | undefined): boolean {
  if (typeof target !== 'string' || target === '') return false;
  try {
    if (target.startsWith('/')) {
      const page = new URL(pageOrigin || ANY_ORIGIN).origin;
      return new URL(target, page).origin === page;
    }
    return Boolean(pageOrigin) && new URL(target).origin === pageOrigin;
  } catch {
    return false;
  }
}
