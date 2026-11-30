// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0

/**
 * What a release decision and a change proposal share: the reason each carries, and how a
 * list of roles is said. Pure. The API checks a reason itself; this is the same check, made
 * before a request is sent.
 */

export const REASON_MIN = 10;
export const REASON_MAX = 500;

/** The check the API makes of a reason. Null when it passes. */
export function reasonError(reason: string): string | null {
  const length = reason.trim().length;
  if (length === 0) return 'A reason is required.';
  if (length < REASON_MIN) return `Give a reason of at least ${REASON_MIN} characters.`;
  if (length > REASON_MAX) return `The reason must be ${REASON_MAX} characters or fewer.`;
  return null;
}

/** "the platform or the security role", "the approver, the platform or the security role". */
export function rolesPhrase(roles: readonly string[]): string {
  const named = roles.map((role) => `the ${role}`);
  if (named.length === 0) return 'no role';
  if (named.length === 1) return `${named[0]} role`;
  return `${named.slice(0, -1).join(', ')} or ${named[named.length - 1]} role`;
}

/** The first twelve characters of a SHA-256 hash, enough for two people to compare. Null for anything else. */
export function shortSha256(hash: unknown): string | null {
  const value = typeof hash === 'string' ? hash.trim() : '';
  return /^[0-9a-f]{64}$/i.test(value) ? value.slice(0, 12) : null;
}
