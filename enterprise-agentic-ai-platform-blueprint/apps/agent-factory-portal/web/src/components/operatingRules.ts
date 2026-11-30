// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0

/** The operating rules the portal follows, as the Documentation page states them. */

const READ_ONLY_RULE =
  'Central visibility does not grant central write access. This portal never changes an agent, a tool gateway, a policy or a cell.';

// With governed actions on, containment is the one thing the portal does in a cell, and only
// where the cell allows it. Saying "never changes an agent" there would not be true.
const GOVERNED_RULE =
  'Central visibility does not grant central write access. This portal never deploys, edits or deletes an agent, a tool gateway, a policy or a cell. The one governed exception is containment: where a cell has given the portal that authority, an authorised person can deny invocation of an agent and stop its sessions. It deletes nothing and a different person can release it.';

// With release approval on, containment is no longer the only thing an authorised person can
// do from the portal that reaches a cell: an approval lets the pipeline deploy to production.
const GOVERNED_RELEASE_RULE =
  'Central visibility does not grant central write access. This portal never deploys, edits or deletes an agent, a tool gateway, a policy or a cell. There are two governed exceptions. Containment: where a cell has given the portal that authority, an authorised person can deny invocation of an agent and stop its sessions. It deletes nothing and a different person can release it. Release approval: an authorised person can answer the production approval of a Workload pipeline, with a reason and beside the evidence. The pipeline deploys, not the portal, and whoever proposed a change that was approved for the Workstream in the last 30 days cannot approve its release.';

/** Said where the deployment takes change proposals: what a proposal is, and what it is not. */
export const PROPOSAL_RULE =
  'A change proposal changes nothing that is deployed. One person proposes, a second person decides, and an approved proposal is a change descriptor that takes effect only when it is merged and the Workload pipeline has run with the new value. The portal holds no repository credential and opens no pull request.';

/** The same either way: the intake is built in the browser and writes nowhere. */
export const ONBOARDING_RULE =
  'The onboarding intake creates nothing. It produces a descriptor and the text of a pull request, which a person opens in the repository under their own identity; the portal holds no repository credential.';

/** The same either way, and whether or not the deployment collects cost: it says what the portal never does about cost. */
export const COST_RULE =
  'Billed cost is read from a snapshot that a scheduled collector takes from AWS Cost Explorer, never by a request of a page. The portal changes no budget and activates no cost allocation tag.';

/**
 * The third rule says what the portal can do in a cell, which depends on the features. The two
 * governed decisions that have a switch of their own count only with governed actions on: with
 * release approval the third rule names it as the second governed exception, and with change
 * proposals a seventh rule says what a proposal is.
 */
export function operatingRules(governedActions: boolean, decisions: { releaseApproval?: boolean; changeProposals?: boolean } = {}): string[] {
  const releaseApproval = governedActions && decisions.releaseApproval === true;
  const changeProposals = governedActions && decisions.changeProposals === true;
  return [
    'Teams consume platform capabilities through code, descriptors and pipelines, not through administrator sessions.',
    'A Workstream cell is changed only by its own pipeline.',
    !governedActions ? READ_ONLY_RULE : releaseApproval ? GOVERNED_RELEASE_RULE : GOVERNED_RULE,
    'The default tool gateway authorises the calling workload with AWS IAM. There are no per-end-user grants in the default profile.',
    ONBOARDING_RULE,
    COST_RULE,
    ...(changeProposals ? [PROPOSAL_RULE] : []),
  ];
}
