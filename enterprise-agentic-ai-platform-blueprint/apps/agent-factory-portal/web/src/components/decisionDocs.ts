// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import type { ScreenDoc } from './cost/costDocs';
import { PROPOSAL_EFFECT_NOTE } from './governance/proposalAccess';

/**
 * What the Documentation page says about release approval and change proposals. One wording,
 * so the page and its test cannot drift. Nothing here is said unless the deployment has the
 * feature switched on.
 */

export interface DecisionFeatures {
  releaseApproval?: boolean;
  changeProposals?: boolean;
}

/** The Proposals page, listed among the screens of a deployment that takes change proposals. */
export const PROPOSALS_SCREEN: ScreenDoc = {
  to: '/proposals',
  name: 'Proposals',
  text: 'Changes proposed to a Workstream’s policy mode or tool subscriptions. One person proposes and a second person decides. An approved proposal yields a change descriptor to download, with a link to the repository’s own new-file page where the deployment names a repository. Nothing is changed until the descriptor is merged and the Workload pipeline has run with the new value.',
};

/** What the Release evidence screen is said to show where release approval is switched on. */
export const RELEASE_EVIDENCE_WITH_APPROVAL =
  'Evaluation runs and the release-gate result recorded for an agent’s builds. A production approval of the agent’s pipeline that waits is shown above them with the evidence for the decision, and a person who may decide approves or rejects it there.';

/**
 * The screens as the page lists them: the Release evidence text says what it shows with
 * release approval, and Proposals stands last where the deployment takes proposals. Unchanged
 * without either feature.
 */
export function withDecisionScreens(screens: readonly ScreenDoc[], features: DecisionFeatures): ScreenDoc[] {
  const listed = screens.map((screen) =>
    features.releaseApproval === true && screen.to === '/release-evidence' ? { ...screen, text: RELEASE_EVIDENCE_WITH_APPROVAL } : screen,
  );
  return features.changeProposals === true ? [...listed, PROPOSALS_SCREEN] : listed;
}

/** The section on release approval: what a decision does, who takes it, and whose name is where. */
export const RELEASE_APPROVAL_DOC: readonly string[] = [
  'A Workload pipeline stops before production at a manual approval. On the agent’s Release evidence, the portal shows the approval that waits and the evidence beside it: the revision, the evaluation gate of that execution, the agent’s registration, risk level and containment, and the changes approved for its Workstream in the last 30 days. Everyone who reads the agent is shown the same evidence.',
  'A person with the approver, the security or the platform role who holds the tenant of every cell that uses the pipeline approves or rejects it, with a reason. Approving lets the execution go on with what follows the approval in the production stage; the pipeline deploys, not the portal. Rejecting fails the execution at the approval. An approval needs the evaluation gate of that execution to have succeeded, or, in a pipeline that has no such gate, a statement that the evidence was reviewed.',
  'Two people: whoever proposed a change that was approved for the Workstream in the last 30 days cannot approve its release, and can still reject it. The decision is handed to AWS CodePipeline by a function of the portal, so the pipeline’s own record names that function’s role and a summary with the portal’s reference; who decided is kept in the portal’s audit trail under the same reference.',
  'A pipeline can also stop at a manual approval that is not its production approval: a hand-off before a stage, or the review of a change set before it is executed. The portal decides none of these. While the pipeline is paused at one and no production approval waits, the Release evidence says so, with the stage and the step, and offers no decision: that step is answered in the pipeline, in AWS CodePipeline.',
  'One kind of pipeline takes no approval through the portal: a Workload pipeline with the managed runtime canary. Its canary takes the production approval only from the approver the pipeline names, with the release receipt as the approval’s summary, and takes exactly one answer to the approval of an execution. An approval given through the portal would fail that execution. The portal tells such a pipeline from its declaration, shows Approve as unavailable with that reason, and takes a rejection, which is then final for the execution: a release starts again as a new execution.',
];

/** The section on change proposals. Its last paragraph is the note every page of the feature shows. */
export const PROPOSALS_DOC: readonly string[] = [
  'A change of a Workstream’s policy mode (between logging and enforcing) or of its tool subscriptions is proposed on the Proposals page, from a Tool Gateway’s Policies tab or from an agent’s Tool subscriptions tab. A promotion to enforcing is proposed beside the promotion check of the gateways that only log, which the API runs again itself. One person proposes, with a reason, and may withdraw the proposal while it waits; a second person approves or rejects it.',
  'The portal holds no repository credential and opens no pull request. An approved proposal yields a change descriptor, a JSON file. The page offers it as a download and, where the deployment names a repository, a link that opens the repository’s own new-file page with the path and the descriptor filled in, under your own identity.',
  PROPOSAL_EFFECT_NOTE,
];
