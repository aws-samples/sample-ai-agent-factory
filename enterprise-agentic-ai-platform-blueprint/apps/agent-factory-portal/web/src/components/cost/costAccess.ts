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
  role?: string | null;
  can_read_fleet_cost?: unknown;
}

/**
 * Whether the caller is shown the cost of the fleet, as far as the profile says.
 *
 * The API says so itself (`can_read_fleet_cost` of `GET /users/me`), and its word decides. It
 * looks at every group of the caller: a member of a finops group whose role is another one is
 * still shown the cost. Only when the profile carries no such word does the role stand in.
 */
export function isShownFleetCost(user: CostReader | null | undefined): boolean {
  if (!user) return false;
  return typeof user.can_read_fleet_cost === 'boolean' ? user.can_read_fleet_cost : readsFleetCost(user.role);
}

/**
 * Whether the menu offers the Cost page: the deployment collects cost (`features.cost` of
 * `/config.json`, the boolean `true` only) and the caller is shown the cost of the fleet.
 */
export function offersCostOverview(features: { cost?: unknown } | null | undefined, user: CostReader | null | undefined): boolean {
  return features?.cost === true && isShownFleetCost(user);
}
