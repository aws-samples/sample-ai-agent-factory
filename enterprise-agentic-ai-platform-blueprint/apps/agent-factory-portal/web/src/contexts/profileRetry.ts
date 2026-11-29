// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0

/** The waits before the two quiet re-reads of the profile, in milliseconds. */
export const PROFILE_RETRY_MS = [1000, 3000] as const;

/**
 * How long to wait before reading the profile again, or null when it is not tried again
 * unasked. `attempt` counts the quiet re-reads already made; `status` is the HTTP status of
 * the failure, undefined when no response arrived.
 *
 * Retried: no response, 429 and any 5xx. Not retried: 401 (the API client has already
 * refreshed the token and decided on a reload), 403 and every other answer, which the same
 * request would get again.
 */
export function profileRetryDelay(attempt: number, status: number | undefined): number | null {
  const retriable = status === undefined || status === 429 || status >= 500;
  return retriable && attempt >= 0 && attempt < PROFILE_RETRY_MS.length ? PROFILE_RETRY_MS[attempt] : null;
}
