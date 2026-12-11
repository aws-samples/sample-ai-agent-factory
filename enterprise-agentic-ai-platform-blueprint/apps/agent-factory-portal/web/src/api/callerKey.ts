// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0

/**
 * The caller key: the value the front end sends in `X-Portal-Caller`.
 *
 * The API hands the key to the signed-in person in the answer of `GET /users/me`
 * (`caller_key`). It is derived from the token's subject with a secret only the API's gateway
 * holds, so nobody else can work out a person's key, and the gateway can check it. The
 * firewall in front of the API counts requests per person on it.
 *
 * To the front end the key is opaque: it is never computed, compared or shown here. It is
 * held in memory by `client.ts` and nowhere else: not in storage, not in the profile the
 * pages read. A reload reads it again.
 *
 * Pure, so every rule is unit tested.
 */

/** `GET /users/me`, relative to the API base: the one request that carries no caller header. */
export const PROFILE_PATH = '/users/me';

/** Longer than any key the API issues (43 characters). A longer value is not used. */
export const MAX_CALLER_KEY_LENGTH = 256;

/** Visible ASCII without spaces: what a header value can carry unchanged. */
const HEADER_SAFE = /^[\x21-\x7e]+$/;

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

/**
 * The caller key of a profile answer, or `null` when it carries none that can be used: the
 * answer is not an object, `caller_key` is absent or `null` (an API reached directly, or an
 * older API), or it is not plain header text of a sensible length. Never throws.
 *
 * A value that cannot be a header is dropped and never sent: it could not be the key the
 * gateway expects, and a line break in it would otherwise fail every request.
 */
export function callerKeyOf(profile: unknown): string | null {
  if (!isRecord(profile)) return null;
  const key = profile.caller_key;
  if (typeof key !== 'string') return null;
  if (key.length > MAX_CALLER_KEY_LENGTH || !HEADER_SAFE.test(key)) return null;
  return key;
}

/** The profile as the pages get it: without the caller key, which no page needs. */
export function withoutCallerKey<T>(profile: T): T {
  if (!isRecord(profile) || !('caller_key' in profile)) return profile;
  const rest: Record<string, unknown> = { ...profile };
  delete rest.caller_key;
  return rest as T;
}

/**
 * Whether a request is the profile read: a GET of exactly `/users/me` relative to the API
 * base, with or without a query string. The API serves that route without a caller header,
 * because its answer is where the key comes from.
 *
 * Anything else is not the profile read, an absolute URL included. Taking another request for
 * it would leave the header off a route that requires it.
 */
export function isProfileRequest(method: string | null | undefined, url: string | null | undefined): boolean {
  if (typeof url !== 'string') return false;
  if ((method ?? 'get').toLowerCase() !== 'get') return false;
  return url.split(/[?#]/, 1)[0] === PROFILE_PATH;
}
