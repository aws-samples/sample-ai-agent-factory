// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0

/**
 * What a release decision and a change proposal share: the reason each carries, how a list of
 * roles is said, and how a request that was answered 403 is headed. Pure. The API checks a
 * reason itself; this is the same check, made before a request is sent.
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

// --- A request that was answered 403 --------------------------------------------------------------

/**
 * The rule a refusal of the API names, as its sentence ends: `PRO-05` for "... (PRO-05-N)".
 * Null for a sentence that names none.
 */
export function refusalRule(message: string | null | undefined): string | null {
  const found = /\(((?:PRO|REL)-\d{2})-N\)/.exec(message ?? '');
  return found ? found[1] : null;
}

/**
 * The rules whose refusal is about who asks: the role, the tenant, or the person's own part in
 * what is decided (the proposer of a proposal, the proposer of a change a release may carry,
 * anyone but the proposer for a withdrawal). Every other rule the API answers 403 for is about
 * what is asked: a tool, a promotion check, how many proposals wait, an evaluation gate, a
 * pipeline that takes its production approval only with a release receipt.
 */
export const AUTHORITY_RULES: ReadonlySet<string> = new Set(['PRO-01', 'PRO-02', 'PRO-03', 'PRO-07', 'REL-01', 'REL-03']);

/**
 * True when a failed request carries a sentence of the API's own (`detail`): the API answered
 * it, and not the gateway or the firewall in front of it, which send none.
 */
export function saidByApi(err: unknown): boolean {
  const detail = typeof err === 'object' && err !== null ? (err as { detail?: unknown }).detail : undefined;
  return typeof detail === 'string' && detail.trim() !== '';
}

/** The heading of a refusal that is not about who asks. The API's sentence under it says why. */
export const REFUSED_TITLE = 'The API refused this request';

/**
 * The heading of a request that was answered 403. Only a refusal by a rule about who asks is
 * headed as a matter of authority (`authority`): a person who holds the authority is not told
 * that they do not because a promotion check counted denials. A refusal the API did not send
 * (its gateway or the firewall answered, with no sentence of the API) says nothing of
 * authority either, and keeps the heading of what was asked for (`fallback`).
 */
export function refusedHeading(input: { message: string; saidByApi: boolean; authority: string; fallback: string }): string {
  if (!input.saidByApi) return input.fallback;
  const rule = refusalRule(input.message);
  return rule !== null && AUTHORITY_RULES.has(rule) ? input.authority : REFUSED_TITLE;
}
