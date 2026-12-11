// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0

/**
 * Who the menu offers the Cost page to. Kept apart from the wording of the page so that the
 * menu, which every visit draws, does not carry that wording in the first download.
 *
 * The API decides who is shown the fleet's cost (`GET /cost/summary` answers 403 to every
 * other caller). This rule only keeps a link that would lead to that refusal out of the
 * menu. It gives nothing: the page itself shows the API's answer, a refusal included.
 */

/**
 * The roles the API shows the cost of the fleet to. It must be the API's own list
 * (`COST_OVERVIEW_ROLES` in `api/portal_api/authorities.py`); a test holds the two equal.
 */
export const COST_OVERVIEW_ROLES: readonly string[] = ['finops', 'platform'];

/** True for a role the API shows the cost of the fleet to. The API's role words are lower case. */
export function readsFleetCost(role: string | null | undefined): boolean {
  return COST_OVERVIEW_ROLES.includes((role ?? '').trim());
}

interface CostReader {
  /**
   * The API's own role word (`portal_role` of `GET /users/me`), in which its lists of roles are
   * written. `role` of the same answer is the console's three-level word (`admin`, `operator`,
   * `viewer`) and names none of them, so it is not read here.
   */
  portal_role?: unknown;
  can_read_fleet_cost?: unknown;
}

/**
 * Whether the caller is shown the cost of the fleet, as far as the profile says.
 *
 * The API says so itself (`can_read_fleet_cost` of `GET /users/me`), and its word decides. It
 * looks at every group of the caller: a member of a finops group whose role is another one is
 * still shown the cost. Only when the profile carries no such word does the role stand in,
 * and then the role as the API names it (`portal_role`).
 */
export function isShownFleetCost(user: CostReader | null | undefined): boolean {
  if (!user) return false;
  if (typeof user.can_read_fleet_cost === 'boolean') return user.can_read_fleet_cost;
  return readsFleetCost(typeof user.portal_role === 'string' ? user.portal_role : null);
}

/**
 * Whether the menu offers the Cost page: the deployment collects cost (`features.cost` of
 * `/config.json`, the boolean `true` only) and the caller is shown the cost of the fleet.
 */
export function offersCostOverview(features: { cost?: unknown } | null | undefined, user: CostReader | null | undefined): boolean {
  return features?.cost === true && isShownFleetCost(user);
}
