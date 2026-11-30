// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0

/**
 * Sentences for the refusals that do not come from the portal API itself.
 *
 * The API's own errors carry `{ "detail": string }` and that sentence is shown as it is. Three
 * layers in front of the API answer without one:
 *
 * - the API's gateway, when its authorizer refuses a request: 403 `{"message":"Forbidden"}`
 *   (401 `{"message":"Unauthorized"}` is handled by the sign-in retry in `client.ts`). The
 *   sentence is shown only after `client.ts` has read the caller key again and the request
 *   was refused with the new one too, or the key had not changed;
 * - the gateway's own request budget: 429 `{"message":"Too Many Requests"}`;
 * - the firewall in front of the site, when a rule blocks a request: 403 with a page that is
 *   not JSON. Its rate limit answers 429 with a `detail`, which needs nothing here.
 *
 * Pure, so it can be unit tested.
 */

export const GATEWAY_FORBIDDEN_MESSAGE =
  "The portal's gateway refused the request before it reached the API. Reload the page and " +
  'try again. If it is refused again, ask an administrator to check the portal deployment.';

export const FIREWALL_BLOCKED_MESSAGE = "The request was blocked by the portal's firewall.";

export const TOO_MANY_REQUESTS_MESSAGE = 'Too many requests. Wait a moment and try again.';

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function hasDetail(body: unknown): boolean {
  if (!isRecord(body)) return false;
  const detail = body.detail;
  return (typeof detail === 'string' && detail.length > 0) || (Array.isArray(detail) && detail.length > 0);
}

/**
 * True for the refusal of the API's gateway itself: 403 with the body `{"message":"Forbidden"}`
 * and no `detail`. The gateway answers so when its authorizer refuses a request, which is
 * before any function of the API runs: nothing was read and nothing was done.
 */
export function isGatewayForbidden(status: number | undefined, body: unknown): boolean {
  return status === 403 && isRecord(body) && !hasDetail(body) && body.message === 'Forbidden';
}

/**
 * The sentence for a refusal whose body carries no `detail`, or `undefined` when there is
 * nothing better to say than the status. `body` is the parsed error body: an object, a string
 * (a page), or `undefined` (empty, unreadable or not JSON).
 *
 * A body with a `detail` always gives `undefined`: the API's sentence wins.
 */
export function gatewayErrorMessage(status: number | undefined, body: unknown): string | undefined {
  if (hasDetail(body)) return undefined;
  if (status === 429) return TOO_MANY_REQUESTS_MESSAGE;
  if (status === 403) {
    // A JSON object is an answer from the gateway or the API; anything else is a block page.
    if (!isRecord(body)) return FIREWALL_BLOCKED_MESSAGE;
    if (isGatewayForbidden(status, body)) return GATEWAY_FORBIDDEN_MESSAGE;
  }
  return undefined;
}
