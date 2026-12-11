// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0

/** What the Documentation page says about billed cost. One wording, so the page and its test cannot drift. */

export interface ScreenDoc {
  to: string;
  name: string;
  text: string;
}

/** The Cost page, listed among the screens of a deployment that collects cost. */
export const COST_SCREEN: ScreenDoc = {
  to: '/cost',
  name: 'Cost',
  text: 'For the finops and platform roles: what AWS billed the accounts whose cells granted the portal a cost reader role, by agent, tenant, application and cost centre, with the status of the cost allocation tags, the budgets of the cells and how many Runtimes carry each tag. A figure that does not exist reads “Not available” with the reason, never zero.',
};

/** The screens with the Cost page after Observability, where the menu has it. Unchanged without the feature. */
export function withCostScreen(screens: readonly ScreenDoc[], cost: boolean | undefined): ScreenDoc[] {
  if (cost !== true) return [...screens];
  const after = screens.findIndex((screen) => screen.to === '/observability');
  return after < 0 ? [...screens, COST_SCREEN] : [...screens.slice(0, after + 1), COST_SCREEN, ...screens.slice(after + 1)];
}

/** The two parts of an agent's Cost tab, after the words "An agent's Cost tab". */
export const BILLED_COST_DOC = {
  billed:
    'is what AWS Cost Explorer reports, in the account of the agent’s Runtime, for the cost that carries the Runtime’s agent-id and tenant-id tags: the month to date and the previous month. What the agent uses in another account is not in the figure. It is read from a snapshot that a scheduled collector writes, so opening the tab causes no AWS Cost Explorer request. It can be up to 24 hours behind, and the current month is an estimate. A figure exists only once the payer account has activated the tags as cost allocation tags. Until then, and wherever cost is not collected or could not be read, the tab says why there is no figure and shows no amount of zero.',
  usage: 'is the agent’s telemetry over a date range: invocations and tokens.',
} as const;
