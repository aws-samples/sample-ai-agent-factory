/**
 * Sourced content for the "Agent Factory Portal (opt-in)" section of the
 * Blueprint project page: what the portal is, the envelope it was validated
 * in, the operating-model rules it keeps, and what is not validated live.
 *
 * Pure data. Every `quote` is a verbatim, single-line substring of the cited
 * file (20 to 120 characters) and every `heading` is a real heading of it
 * (checked by projects.test.ts). The envelope is narrower than the
 * Blueprint's own: the values here say only what the README subsection
 * "Agent Factory Portal envelope (opt-in)", the operator guide and the three
 * evidence records say.
 *
 * A value that says something was validated names the commit whose build the
 * run was made on, as the README and the records do. The build the branch
 * publishes is the one made from commit b54004e, on which the gate of
 * 2026-12-05 was run. The final gate ran on the build of commit dc8da49, and
 * the regression was repeated on a946825, with which the tenant-tag guard was
 * attached once. A run on one of those two, or on the earlier commit 4b082b8,
 * that was not repeated on the published build is named as such
 * (projects.test.ts holds the rows that state a validation to that).
 */
import type { Fact, Source } from '../facts';
import { BLUEPRINT, BLUEPRINT_README_PATH } from './blueprint-golden-paths';

/** The operator guide. */
export const PORTAL_GUIDE = `${BLUEPRINT}/docs/AGENT_FACTORY_PORTAL.md`;
/** Evidence record: the read-only milestone, and governed registration and approval. */
export const PORTAL_EVIDENCE_READ_ONLY = `${BLUEPRINT}/docs/evidence/agent-factory-portal-read-only-milestone.md`;
/** Evidence record: inventory, containment and life after approval. */
export const PORTAL_EVIDENCE_CONTAINMENT = `${BLUEPRINT}/docs/evidence/agent-factory-portal-inventory-and-containment.md`;
/** Evidence record: the items the second record left open, the three further opt-ins, and the validation of the published build. */
export const PORTAL_EVIDENCE_OPEN_ITEMS = `${BLUEPRINT}/docs/evidence/agent-factory-portal-open-items.md`;
/** The portal's two applications (API and web). */
export const PORTAL_APPS_DIR = `${BLUEPRINT}/apps/agent-factory-portal`;

/** README subsection that states the portal's own envelope. */
export const PORTAL_ENVELOPE_HEADING = 'Agent Factory Portal envelope (opt-in)';
/** Fragment of that subsection on the rendered README page. */
export const PORTAL_ENVELOPE_ANCHOR = 'agent-factory-portal-envelope-opt-in';
/** Heading of the record's own list of what is not validated. */
export const PORTAL_NOT_VALIDATED_HEADING = 'Not validated yet';
/** The commit whose build the branch publishes, as the README, the guide and the latest record name it. The gate of 2026-12-05 was run on it. */
export const PORTAL_PUBLISHED_BUILD = 'b54004e';
/** The commit, one before the published one, on whose build the gate of 2026-12-05 was first run. One approval of a record met a conflict there, and three checks failed on it. */
export const PORTAL_GATE_FIRST_BUILD = '061831e';
/** The commit on whose build the regression was repeated, and with whose build the tenant-tag guard was attached. It adds three things to the build of the final gate, and the published build adds to it. */
export const PORTAL_REGRESSION_BUILD = 'a946825';
/** The commit on whose build the final gate ran. */
export const PORTAL_FINAL_GATE_BUILD = 'dc8da49';
/** The earlier commit on whose build four runs were made that were repeated on none of the three builds above. */
export const PORTAL_EARLIER_BUILD = '4b082b8';
/** Heading of the record's section on the regression, which was repeated on the build of PORTAL_REGRESSION_BUILD. */
export const PORTAL_REGRESSION_HEADING = 'The regression on the build of commit `a946825`';
/** Heading of the record's section on the gate that was run on the published build. */
export const PORTAL_GATE_HEADING = 'The gate on the build of commit `b54004e`';
/** Heading of the record's section on the run that attached the tenant-tag guard as a service control policy. */
export const PORTAL_GUARD_ATTACHED_HEADING = 'The tenant-tag guard, attached as a service control policy';

/** Doc index ids (src/content/docs.ts) of the pages rendered from the portal's documents. */
export const PORTAL_GUIDE_DOC_ID = 'blueprint/docs/agent-factory-portal';
export const PORTAL_EVIDENCE_DOC_IDS = [
  'blueprint/docs/evidence/portal-read-only-milestone',
  'blueprint/docs/evidence/portal-inventory-and-containment',
  'blueprint/docs/evidence/portal-open-items',
] as const;

const ENVELOPE: Source = { file: BLUEPRINT_README_PATH, heading: PORTAL_ENVELOPE_HEADING };

/** What the portal is, in the words of its guide. */
export const portalIntro = {
  text: 'The Agent Factory Portal is the product surface of the Agent Factory. It is opt-in: nothing else in the Blueprint depends on it, and a deployment without it behaves exactly as before.',
  source: {
    file: PORTAL_GUIDE,
    quote: 'It is opt-in. Nothing else in the blueprint depends on it',
  } satisfies Source,
};

/** How the envelope relates to the Blueprint's own. */
export const portalEnvelopeNote = {
  text: 'The portal has an envelope of its own, narrower than the Blueprint envelope and bounded by three evidence records.',
  source: {
    ...ENVELOPE,
    quote: 'The portal stages have an envelope of their own, and it is narrower than the one above.',
  } satisfies Source,
};

/** One row of the envelope table. */
export interface PortalFact {
  label: string;
  fact: Fact;
}

/** The validated envelope, one sourced value per row. */
export const portalFacts: PortalFact[] = [
  {
    label: 'Status',
    fact: {
      value:
        'Opt-in and read-only by default. Governed registration and approval, incident containment, two further reads per cell, billed cost, release approval and change proposals are opt-ins of their own, each off unless a deployment asks for it.',
      source: {
        file: PORTAL_GUIDE,
        quote: 'The portal is read-only by default: the agent inventory, assurance and operations views, and the governance catalog.',
      },
      evidence: [{ file: PORTAL_GUIDE, quote: 'Each is off unless a deployment asks for it.' }],
    },
  },
  {
    label: 'Build validated',
    fact: {
      value: `The build made from commit ${PORTAL_PUBLISHED_BUILD}. Its validation has three parts, on three builds. The final gate ran on the build of commit ${PORTAL_FINAL_GATE_BUILD}: both application bundles were built from a clean checkout of that commit, and the deployed portal was updated to it. The build of ${PORTAL_REGRESSION_BUILD} adds the corrected statements of the tenant-tag guard, the rule of the portal API that a Runtime or Tool Gateway whose tags hold the tenant key in more than one spelling names no tenant, and the reworded note of the fleet page on shared accounts. It was deployed over the build of ${PORTAL_FINAL_GATE_BUILD} on 2026-12-01, the regression was repeated on it, and the tenant-tag guard was attached once with it deployed. The build of ${PORTAL_PUBLISHED_BUILD} adds to it what the branch gained until 2026-12-05: the removal of twelve results of a code analysis, the report of a pause at a step the portal does not decide, the refusal of an approval that a pipeline takes only with a release receipt, the fixes of a review of release approval, and further attempts of a status change that the registry answers with a conflict. It was deployed on 2026-12-05, and the gate was run on it. A run that was made on an earlier build and was not repeated on ${PORTAL_PUBLISHED_BUILD} stands for it only as far as the code that run exercises did not change between the two commits. Every line of the validated list in the README names the commit whose build its run was made on, or says that its record names none.`,
      source: {
        ...ENVELOPE,
        quote: 'The build this branch publishes is the one made from commit `b54004e` of this repository',
      },
      evidence: [
        {
          file: PORTAL_EVIDENCE_OPEN_ITEMS,
          quote: 'build this branch publishes: the build of commit `b54004e`, which this record',
        },
        {
          ...ENVELOPE,
          quote: 'The final gate ran on the build of commit `dc8da49`',
        },
        {
          file: PORTAL_EVIDENCE_OPEN_ITEMS,
          heading: PORTAL_REGRESSION_HEADING,
          quote: '2026-12-01. The build of `a946825` was deployed over the final build, from a',
        },
        {
          ...ENVELOPE,
          quote: 'The regression was repeated on it, and the tenant-tag guard was attached once with it deployed',
        },
        {
          ...ENVELOPE,
          quote: 'The build of `b54004e` adds to it what the branch gained until 2026-12-05',
        },
        {
          file: PORTAL_EVIDENCE_OPEN_ITEMS,
          heading: PORTAL_GATE_HEADING,
          quote: '2026-12-05. Two builds were deployed that day, one after the other, each from',
        },
      ],
    },
  },
  {
    label: 'Validated in',
    fact: {
      value:
        'One nonproduction environment in eu-west-1, with the edge stage in us-east-1. Recorded from 2026-11-27 to 2026-12-05 in three evidence records.',
      source: {
        ...ENVELOPE,
        quote: '**One nonproduction environment.** `eu-west-1`, with the edge stage in `us-east-1`',
      },
      evidence: [
        {
          file: PORTAL_EVIDENCE_CONTAINMENT,
          quote: 'Recorded 2026-11-27 and 2026-11-28. Region `eu-west-1` (edge stage in `us-east-1`',
        },
        {
          file: PORTAL_EVIDENCE_OPEN_ITEMS,
          quote: 'Recorded from 2026-11-29 to 2026-12-05. Region `eu-west-1` (edge stage in',
        },
      ],
    },
  },
  {
    label: 'How it was deployed',
    fact: {
      value:
        'By operators, one stage at a time: the portal stage and the stages of the cell account through CloudFormation execution roles that hold only the rendered documents, the billing tag reader stage of the management account through a role that holds only its own document, and the two Registry stages with operator credentials. The Platform and Workload pipelines deployed no portal stage.',
      source: {
        ...ENVELOPE,
        quote: 'Neither the Platform pipeline nor the Workload pipeline deployed a portal stage.',
      },
      evidence: [
        {
          file: PORTAL_EVIDENCE_OPEN_ITEMS,
          heading: 'Method',
          quote: 'Every stack was created or updated through a CloudFormation',
        },
      ],
    },
  },
  {
    label: 'Sign-in validated live',
    fact: {
      value: `Amazon Cognito user pool with local users and TOTP. Workforce sign-in over SAML through AWS IAM Identity Center, on a second environment, on the builds of commits ${PORTAL_EARLIER_BUILD} and ${PORTAL_FINAL_GATE_BUILD}; that run was not repeated on ${PORTAL_REGRESSION_BUILD} or on ${PORTAL_PUBLISHED_BUILD}. Microsoft Entra ID is covered by unit and conformance tests and is not validated live.`,
      source: {
        file: PORTAL_GUIDE,
        heading: 'Sign-in options',
        quote: 'this option is covered by unit and conformance tests and is not validated live.',
      },
      evidence: [
        {
          file: PORTAL_EVIDENCE_OPEN_ITEMS,
          quote: 'Workforce sign-in over SAML was then validated on 2026-11-30, 01:27 to 02:32',
        },
        {
          file: PORTAL_EVIDENCE_OPEN_ITEMS,
          quote: 'It was validated again on 2026-11-30, 12:38 to',
        },
        {
          ...ENVELOPE,
          quote: 'once on the build of commit `4b082b8` and once on the build of commit `dc8da49`',
        },
        {
          ...ENVELOPE,
          quote: 'It was not repeated on `a946825` or on `b54004e`.',
        },
      ],
    },
  },
  {
    label: 'Writes to a Workstream cell',
    fact: {
      value: 'None, except incident containment in a cell that deploys the containment stage.',
      source: {
        file: PORTAL_GUIDE,
        heading: 'Incident containment (opt-in, per cell)',
        quote: 'Containment is the one write the portal can perform in a Workstream account.',
      },
      evidence: [{ file: PORTAL_GUIDE, quote: 'A cell grants it by deploying a role of its own' }],
    },
  },
  {
    label: 'Reads',
    fact: {
      value:
        'Scoped by tenant by default: the four central roles read the fleet, and every other role reads the tenants its groups hold.',
      source: {
        file: PORTAL_GUIDE,
        heading: 'What each role reads',
        quote: 'the four central roles read the fleet, and every other role reads the tenants its groups hold',
      },
    },
  },
  {
    label: 'API exposure',
    fact: {
      value:
        'Reached only through the web distribution and its web ACL, with a request limit per person and per source address.',
      source: {
        file: PORTAL_GUIDE,
        heading: 'Request path',
        quote: 'so the allow list and the web ACL stand in front of every API request',
      },
    },
  },
  {
    label: 'Containment timing',
    fact: {
      value:
        'The portal states about 90 seconds for a contain to close and about 5 minutes for a release to reopen, from measurements on a live Runtime that were made on the portal release before this one.',
      source: {
        file: PORTAL_GUIDE,
        heading: 'Incident containment',
        quote: 'The portal therefore says "within about 90 seconds" for a contain and "about 5 minutes" for a release.',
      },
      evidence: [
        {
          file: PORTAL_GUIDE,
          heading: 'Incident containment',
          quote: 'Measured on a live Runtime under steady calls, on the release before this one',
        },
      ],
    },
  },
  {
    label: 'Separation of duties',
    fact: {
      value:
        'The person who submitted a record cannot decide it, the person who contained an agent cannot release it, and the person who made a change proposal cannot decide it.',
      source: {
        file: PORTAL_GUIDE,
        heading: 'Governed registration and approval (opt-in)',
        quote: 'The person who submitted a record cannot decide it, whatever their role.',
      },
      evidence: [
        {
          file: PORTAL_GUIDE,
          heading: 'Incident containment',
          quote: 'The person who contained an agent cannot release it. A second person must.',
        },
        {
          file: PORTAL_GUIDE,
          heading: 'Change proposals',
          quote: 'The person who made a proposal does not decide it. The `platform` role does not bypass it',
        },
      ],
    },
  },
  {
    label: 'A change that starts in the portal',
    fact: {
      value:
        'Leaves it as a descriptor for a pull request. The portal holds no repository credential and opens no pull request. The pipeline change that would make a merged descriptor take effect by itself is not built: the person who operates the pipeline applies it.',
      source: {
        file: PORTAL_GUIDE,
        quote: 'The portal holds no repository credential and opens no pull request',
      },
      evidence: [
        {
          file: PORTAL_GUIDE,
          heading: 'Change proposals',
          quote: 'So merging a descriptor changes no run of the pipeline.',
        },
      ],
    },
  },
  {
    label: 'Billed cost (opt-in)',
    fact: {
      value: `The pages read a snapshot that a scheduled collector stores, so no request to the portal reaches AWS Cost Explorer. On the build of commit ${PORTAL_FINAL_GATE_BUILD} the totals of an account equaled what AWS Cost Explorer answers when it is asked directly, and on each of the builds of commits ${PORTAL_REGRESSION_BUILD} and ${PORTAL_PUBLISHED_BUILD} the cost module passed 8 of 8 again. An allocation by tag is not validated: the cost allocation tags were activated on 2026-11-29, and no cost carried a tag value at the final gate.`,
      source: {
        file: PORTAL_GUIDE,
        heading: 'Billed cost (opt-in)',
        quote: 'No request to the portal reaches AWS Cost Explorer.',
      },
      evidence: [
        {
          file: PORTAL_EVIDENCE_OPEN_ITEMS,
          heading: 'Billed cost',
          quote: 'The totals of the cell account equal what AWS Cost Explorer answers when it is asked directly',
        },
        {
          file: PORTAL_EVIDENCE_OPEN_ITEMS,
          heading: PORTAL_REGRESSION_HEADING,
          quote: 'The cost module passed 8 of 8 on the build of `a946825`',
        },
        {
          file: PORTAL_EVIDENCE_OPEN_ITEMS,
          heading: PORTAL_GATE_HEADING,
          quote: 'The cost module passed 8 of 8 on the build of `b54004e`',
        },
        {
          file: PORTAL_EVIDENCE_OPEN_ITEMS,
          heading: PORTAL_NOT_VALIDATED_HEADING,
          quote: 'figure. The cost allocation tags were activated on 2026-11-29, and no cost',
        },
      ],
    },
  },
  {
    label: 'Release approval (opt-in)',
    fact: {
      value: `A person who may decide it answers the production approval of the Workload pipeline of a cell in the portal, with the evidence of the release beside it. The pipeline deploys; the portal hands over the decision and records who took it. Validated on the build of commit ${PORTAL_FINAL_GATE_BUILD} against a fixture pipeline that deploys nothing, and not on a Workload pipeline of the Blueprint. On the build of commit ${PORTAL_REGRESSION_BUILD} the release approval module passed 11 of 11 again. On the build of commit ${PORTAL_PUBLISHED_BUILD} the module ran twice against the fixture, which holds no canary. With one more manual approval in a stage before Prod, which stands for a step the portal does not decide, it passed 12 checks and 1 was skipped: the pause was reported with its stage and its action to every person who reads the agent, and an approval and a rejection were each refused while the pipeline was paused. With the mark by which the portal tells a pipeline that takes its production approval only with a release receipt, it passed 10 checks and 3 were skipped: no approval was offered, an approval was refused to each of the three people who may decide, and a rejection was taken. These runs show no Workload pipeline of the Blueprint and no canary.`,
      source: {
        file: PORTAL_GUIDE,
        quote: 'The pipeline deploys; the portal hands over the decision and records who took it.',
      },
      evidence: [
        {
          file: PORTAL_EVIDENCE_OPEN_ITEMS,
          heading: 'Checks',
          quote: 'The release approval module passed 11 of 11 on the final build, with none skipped',
        },
        {
          file: PORTAL_EVIDENCE_OPEN_ITEMS,
          heading: PORTAL_REGRESSION_HEADING,
          quote: 'The release approval module passed 11 of 11 on the build of `a946825`',
        },
        {
          file: PORTAL_EVIDENCE_OPEN_ITEMS,
          heading: PORTAL_GATE_HEADING,
          quote: 'With the pause the release approval module passed 12 checks on the build of `b54004e`, and 1 was skipped',
        },
        {
          file: PORTAL_EVIDENCE_OPEN_ITEMS,
          heading: PORTAL_GATE_HEADING,
          quote: 'With the receipt marker the release approval module passed 10 checks on the build of `b54004e`, and 3 were skipped',
        },
        {
          file: PORTAL_EVIDENCE_OPEN_ITEMS,
          heading: 'Release approval: a pause before `Prod`, and the receipt marker',
          quote: 'What these runs reach: a fixture, one pause at one step, and a marker action.',
        },
        {
          file: PORTAL_EVIDENCE_OPEN_ITEMS,
          heading: PORTAL_NOT_VALIDATED_HEADING,
          quote: '- Release approval on a Workload pipeline of the blueprint. The release check',
        },
      ],
    },
  },
  {
    label: 'Change proposals (opt-in)',
    fact: {
      value: `One person proposes a change to the policy mode of the Tool Gateways of a Workstream or to the tools it subscribes to, and a second person decides it. An approval yields a change descriptor and nothing else. Validated on the build of commit ${PORTAL_FINAL_GATE_BUILD} for the addition of a tool. On each of the builds of commits ${PORTAL_REGRESSION_BUILD} and ${PORTAL_PUBLISHED_BUILD} the change proposals module passed 8 checks again, and 1 was skipped.`,
      source: {
        file: PORTAL_GUIDE,
        heading: 'Change proposals (opt-in)',
        quote: 'An approval yields a change descriptor, a JSON document, and nothing else.',
      },
      evidence: [
        {
          file: PORTAL_EVIDENCE_OPEN_ITEMS,
          heading: 'Checks',
          quote: 'The change proposals module passed 8 checks on the final build, and 1 was skipped',
        },
        {
          file: PORTAL_EVIDENCE_OPEN_ITEMS,
          heading: PORTAL_REGRESSION_HEADING,
          quote: 'The change proposals module passed 8 checks on the build of `a946825`, and 1 was skipped',
        },
        {
          file: PORTAL_EVIDENCE_OPEN_ITEMS,
          heading: PORTAL_GATE_HEADING,
          quote: 'The change proposals module passed 8 checks on the build of `b54004e`, and 1 was skipped',
        },
        {
          file: PORTAL_EVIDENCE_OPEN_ITEMS,
          heading: PORTAL_NOT_VALIDATED_HEADING,
          quote: '- Change proposals for the policy mode with their promotion check, and the',
        },
      ],
    },
  },
  {
    label: 'Tenant-tag guard (opt-in)',
    fact: {
      value: `A service control policy for accounts that several tenants share. Its statements were measured four times as the identity policy of probe roles and corrected to the set of the fourth measurement: ten statements, 3,773 characters as one policy. With the statements of commit ${PORTAL_REGRESSION_BUILD} the guard was then validated attached as a service control policy, once, for 37 minutes 6 seconds, to one shared account in eu-west-1. Inside the policy none of 175 steps of the matrix differed from the statements, 203 of the 205 cases of the cases file were sent, each of the 93 refusals named the policy, all 255 other spellings of the tag key were refused, 767 untag requests by another tenant after a create or an assignment were refused, a deployment through AWS CloudFormation under an execution role without a tenant tag passed, and the limit of a session tag is as the guide states it. The tenant a resource was just assigned to sent 202 untag requests for its own tag: 83 were refused while authorization did not yet see the tag, and 119 passed once it did. The portal of the build of commit ${PORTAL_REGRESSION_BUILD} reported the account as verified at its read 14 minutes 14 seconds after the attachment and as not found at its read 30 seconds after the detachment, and its shared accounts module passed 4 of 4 with each expectation.`,
      source: {
        file: PORTAL_GUIDE,
        heading: 'Accounts shared by several tenants',
        quote: 'the set that was measured, and the guard was validated attached as a service control policy, once.**',
      },
      evidence: [
        {
          file: PORTAL_EVIDENCE_OPEN_ITEMS,
          heading: 'The tenant-tag guard, measured before any attachment',
          quote: 'Four runs on 2026-11-30 each measured the statements as the identity policy of',
        },
        {
          file: PORTAL_EVIDENCE_OPEN_ITEMS,
          heading: 'The fourth measurement, the statements the repository holds now',
          quote: '21:59 to 23:25 UTC. This run is of no build either: it was made of statements',
        },
        {
          file: PORTAL_EVIDENCE_OPEN_ITEMS,
          heading: PORTAL_GUARD_ATTACHED_HEADING,
          quote: '2026-12-01. The guard was attached as a service control policy, once, for 37',
        },
        {
          file: PORTAL_EVIDENCE_OPEN_ITEMS,
          heading: 'Inside the policy',
          quote: '203 of the 205 cases were sent inside the policy',
        },
        {
          file: PORTAL_EVIDENCE_OPEN_ITEMS,
          heading: 'Inside the policy',
          quote: '202 requests in two series. 83 were refused while authorization did not yet see the tag',
        },
        {
          file: PORTAL_EVIDENCE_OPEN_ITEMS,
          heading: 'The portal, with the guard attached and after the detachment',
          quote: '- The portal reported the shared account as verified at its read 14 minutes 14',
        },
      ],
    },
  },
  {
    label: 'Tenant-tag guard: before it is attached or detached',
    fact: {
      value:
        "Three things that the attachment run measured. A session that is already in use keeps its earlier answer from Amazon Bedrock AgentCore for 300 seconds from its first request, after an attachment and after a detachment alike, while a new session has the new answer within seconds. A tag request can be decided on the earlier tags after a tag change, up to 292.6 seconds after it in that run and 244.5 seconds in the fourth measurement of the statements as an identity policy: leave five minutes. AWS CloudTrail records a request to Amazon Bedrock AgentCore that the policy refused as AccessDenied with no message, so a watch for refusals by the guard must not look for the policy's name.",
      source: {
        file: PORTAL_GUIDE,
        heading: 'Accounts shared by several tenants',
        quote: 'What to know before a guard is attached or detached, each measured in that run:',
      },
      evidence: [
        {
          file: PORTAL_EVIDENCE_OPEN_ITEMS,
          heading: 'What the run measured on the way',
          quote: '- A session that is already in use keeps its earlier answer from Amazon',
        },
        {
          file: PORTAL_EVIDENCE_OPEN_ITEMS,
          heading: 'What the run measured on the way',
          quote: '- A tag request was decided on the earlier tags up to 292.6 seconds after a',
        },
        {
          file: PORTAL_EVIDENCE_OPEN_ITEMS,
          heading: 'What the run measured on the way',
          quote: '- AWS CloudTrail records a request to Amazon Bedrock AgentCore that the policy',
        },
      ],
    },
  },
  {
    label: 'Telemetry',
    fact: {
      value: 'Links to Amazon CloudWatch Omni, and reads the Omni Context Graph of its own account only.',
      source: {
        file: PORTAL_GUIDE,
        heading: 'Hand-off to Amazon CloudWatch Omni',
        quote: 'The portal does not repeat what Omni does.',
      },
      evidence: [
        {
          file: PORTAL_GUIDE,
          quote: 'An Omni space can be read only from its own account, so cells in other accounts are linked to but not read.',
        },
      ],
    },
  },
  {
    label: 'Live checks',
    fact: {
      value: `On the build of commit ${PORTAL_FINAL_GATE_BUILD}: the six earlier live modules passed again through the distribution with the caller key, 88 passed and 2 opt-in checks skipped; the five feature modules passed 22 checks and 3 were skipped; the cost module passed 8 of 8, the release approval module 11 of 11, and the change proposals module 8 with 1 skipped. The edge module passed 9 of its 10 checks, and the tenth failed on a defect of the check. On the build of commit ${PORTAL_REGRESSION_BUILD} the same modules ran again: the six passed 88 checks and 2 were skipped; the five feature modules passed 22 checks and 3 were skipped; the cost module passed 8 of 8, the release approval module 11 of 11, and the change proposals module 8 with 1 skipped. The edge module passed 10 of 10, with its tenth check corrected. On the build of commit ${PORTAL_PUBLISHED_BUILD} the same modules ran again: the six passed 88 checks and 2 were skipped; the five feature modules passed 22 checks and 3 were skipped; the cost module passed 8 of 8, and the change proposals module 8 with 1 skipped. The release approval module ran twice against the fixture pipeline: with a pause before its stage Prod it passed 12 checks and 1 was skipped, and with the mark of a release receipt it passed 10 checks and 3 were skipped. The edge module passed 10 of 10. The same gate was first run that day on the build of commit ${PORTAL_GATE_FIRST_BUILD}, which is one commit earlier: there the registry answered one approval of a record with a conflict, and three checks of the six modules failed on it. The wiring of the two sweep alarms was checked on the builds of ${PORTAL_FINAL_GATE_BUILD}, ${PORTAL_REGRESSION_BUILD} and ${PORTAL_PUBLISHED_BUILD}, and not on ${PORTAL_GATE_FIRST_BUILD}.`,
      source: {
        file: PORTAL_EVIDENCE_OPEN_ITEMS,
        heading: 'Checks',
        quote: 'On the final build the six modules passed 88 checks again, and the same 2 opt-in checks were skipped',
      },
      evidence: [
        {
          file: PORTAL_EVIDENCE_OPEN_ITEMS,
          heading: PORTAL_REGRESSION_HEADING,
          quote: 'On the build of `a946825` the six modules passed 88 checks, and 2 were skipped',
        },
        {
          file: PORTAL_EVIDENCE_OPEN_ITEMS,
          heading: PORTAL_REGRESSION_HEADING,
          quote: 'The five feature modules passed 22 checks on the build of `a946825`, and 3 were skipped',
        },
        {
          file: PORTAL_EVIDENCE_OPEN_ITEMS,
          heading: PORTAL_REGRESSION_HEADING,
          quote: 'On the build of `a946825` the edge module passed 10 of 10',
        },
        {
          file: PORTAL_EVIDENCE_OPEN_ITEMS,
          heading: 'The alarm wiring, on the build of `a946825`',
          quote: '`a946825`, each alarm executed its action on the topic. The notification was in',
        },
        {
          file: PORTAL_EVIDENCE_OPEN_ITEMS,
          heading: PORTAL_GATE_HEADING,
          quote: 'On the build of `b54004e` the six modules passed 88 checks, and 2 were skipped',
        },
        {
          file: PORTAL_EVIDENCE_OPEN_ITEMS,
          heading: PORTAL_GATE_HEADING,
          quote: 'The five feature modules passed 22 checks on the build of `b54004e`, and 3 were skipped',
        },
        {
          file: PORTAL_EVIDENCE_OPEN_ITEMS,
          heading: PORTAL_GATE_HEADING,
          quote: 'On the build of `b54004e` the edge module passed 10 of 10',
        },
        {
          file: PORTAL_EVIDENCE_OPEN_ITEMS,
          heading: PORTAL_GATE_HEADING,
          quote: 'conflict that the registry answered to a status change, and three checks',
        },
        {
          file: PORTAL_EVIDENCE_OPEN_ITEMS,
          heading: 'The alarm wiring, on the build of `b54004e`',
          quote: '04:27 UTC: 2 passed. Set to ALARM by hand on the build of `b54004e`, each',
        },
        {
          file: PORTAL_EVIDENCE_OPEN_ITEMS,
          heading: 'Checks',
          quote: 'The five feature modules passed 22 checks on the final build, and 3 were skipped',
        },
        {
          file: PORTAL_EVIDENCE_OPEN_ITEMS,
          heading: 'Checks',
          quote: 'The cost module passed 8 of 8 on the final build',
        },
        {
          file: PORTAL_EVIDENCE_OPEN_ITEMS,
          heading: 'Checks',
          quote: '9 passed, 1 failed. The failure is a defect of the check',
        },
      ],
    },
  },
  {
    label: 'Runs not repeated on the published build',
    fact: {
      value: `Four runs were made on the build of commit ${PORTAL_EARLIER_BUILD} and not repeated on ${PORTAL_FINAL_GATE_BUILD}, on ${PORTAL_REGRESSION_BUILD} or on ${PORTAL_PUBLISHED_BUILD}: the dead-letter path of the sweep queue with the backlog alarm, a Runtime with 2,200 live sessions, a rotation of the origin secret, and the flood at 50 requests a second. One run of ${PORTAL_FINAL_GATE_BUILD} was not repeated on ${PORTAL_REGRESSION_BUILD} or on ${PORTAL_PUBLISHED_BUILD}: workforce sign-in over SAML, with its second environment. One run of ${PORTAL_REGRESSION_BUILD} was not repeated on ${PORTAL_PUBLISHED_BUILD}: the tenant-tag guard attached as a service control policy. Between ${PORTAL_EARLIER_BUILD} and ${PORTAL_FINAL_GATE_BUILD} the sweeper, the sweep rules, the containment flow and rules, the sweep queue code, the cell roles, the gateway authorizer module, the token verification, the origin secret construct and the edge web ACL construct did not change. Between ${PORTAL_FINAL_GATE_BUILD} and ${PORTAL_REGRESSION_BUILD} two things changed that those runs went through, the read path of the API and the containment flow with its rules, each in how it takes a tenant from the tags of a resource. Both ran again in the regression on ${PORTAL_REGRESSION_BUILD}. Between ${PORTAL_REGRESSION_BUILD} and ${PORTAL_PUBLISHED_BUILD} three things changed that those runs went through: the read path of the API, the gateway authorizer module and, in the two governed-action modules of the second environment, the functions that register a record and that change its status. All three answered the gate on ${PORTAL_PUBLISHED_BUILD}. The statements of the tenant-tag guard and the reader of the guard in the portal did not change between those two commits. A contain with thousands of sessions, a contain whose sweep fails, a rotation of the origin secret, a flood at 50 requests a second, workforce sign-in over SAML, a stack created from nothing and an attached tenant-tag guard were not repeated on ${PORTAL_PUBLISHED_BUILD}.`,
      source: {
        file: PORTAL_EVIDENCE_OPEN_ITEMS,
        heading: 'Runs on the build of commit `4b082b8`',
        quote: 'These four were not repeated on the final build.',
      },
      evidence: [
        {
          file: PORTAL_EVIDENCE_OPEN_ITEMS,
          heading: 'Runs on the build of commit `4b082b8`',
          quote: 'edge web ACL construct did not change. `git diff --stat 4b082b8 dc8da49` on',
        },
        {
          file: PORTAL_EVIDENCE_OPEN_ITEMS,
          heading: 'What the regression did not repeat, and how far those runs stand',
          quote: 'Each of those runs stands for the build of `a946825` only as far as the code',
        },
        {
          file: PORTAL_EVIDENCE_OPEN_ITEMS,
          heading: 'What the gate of 2026-12-05 did not repeat, and how far those runs stand',
          quote: 'Each of those runs stands for the build of `b54004e` only as far as what it',
        },
        {
          ...ENVELOPE,
          quote: 'Of what changed, the runs that were not repeated went through three things',
        },
        {
          ...ENVELOPE,
          quote: 'a stack created from nothing and an attached tenant-tag guard were not repeated on `b54004e`',
        },
      ],
    },
  },
  {
    label: 'Completion conditions',
    fact: {
      value:
        'Of the seven conditions of README section 6.6, the records hold the authorized positive call, the adversarial twin with an exact denial, and teardown with a direct inventory. They hold no reviewed pipeline deployment, no live mutation that removes a control, and no rollback and re-run.',
      source: {
        ...ENVELOPE,
        quote: 'They hold no reviewed pipeline deployment, no live mutation that removes a control, and no rollback and re-run.',
      },
    },
  },
  {
    label: 'Removal',
    fact: {
      value: 'Release every contained agent first, then delete the stacks in reverse order with the portal teardown script.',
      source: {
        file: PORTAL_GUIDE,
        heading: 'Removal',
        quote: 'Release every contained agent first: deleting the portal does not lift a containment',
      },
    },
  },
];

/** A statement with the repository text behind it. */
export interface PortalStatement {
  id: string;
  text: string;
  sources: Source[];
}

/** The operating-model rules the portal keeps, from its guide. */
export const portalRules: PortalStatement[] = [
  {
    id: 'record-and-decision',
    text: 'It is the system of record and decision for agents, not an administration console.',
    sources: [{ file: PORTAL_GUIDE, quote: 'The portal is the system of record and decision for agents' }],
  },
  {
    id: 'no-cell-mutation',
    text: 'It creates no resource in a Workstream account and holds no mutating permission there.',
    sources: [
      {
        file: PORTAL_GUIDE,
        heading: 'Operating-model rules it keeps',
        quote: 'The portal creates no resource in a Workstream account and holds no mutating permission there.',
      },
    ],
  },
  {
    id: 'descriptor-not-change',
    text: 'Where a change starts in the portal, the result is a descriptor for a pull request and not a change.',
    sources: [
      {
        file: PORTAL_GUIDE,
        heading: 'Operating-model rules it keeps',
        quote: 'the result is a descriptor for a pull request and not a change',
      },
    ],
  },
  {
    id: 'read-api-get-only',
    text: 'The read API has GET routes only, and each opt-in adds its own function, role and routes.',
    sources: [{ file: PORTAL_GUIDE, heading: 'Architecture', quote: 'The read API has `GET` routes only.' }],
  },
  {
    id: 'decisions-deploy-nothing',
    text: 'Registration and approval record decisions about agents. They deploy nothing.',
    sources: [
      {
        file: PORTAL_GUIDE,
        heading: 'Governed registration and approval (opt-in)',
        quote: 'Registration and approval record decisions about agents. They deploy nothing',
      },
    ],
  },
  {
    id: 'release-decision-not-deployment',
    text: 'With release approval it answers the production approval of the Workload pipeline of a cell. The pipeline deploys, and an approval lets a release that the pipeline already built go on.',
    sources: [
      {
        file: PORTAL_GUIDE,
        heading: 'Operating-model rules it keeps',
        quote: 'the pipeline deploys, and an approval lets a release that the pipeline already built go on',
      },
    ],
  },
  {
    id: 'cost-readers-read-only',
    text: 'The cost reader and the billing tag reader are read-only roles of their own, deployed by the accounts that grant them.',
    sources: [
      {
        file: PORTAL_GUIDE,
        heading: 'Operating-model rules it keeps',
        quote: 'The cost reader and the billing tag reader are read-only roles of their own, with closed lists of actions.',
      },
    ],
  },
  {
    id: 'reading-wide-no-authority',
    text: 'Reading wide gives no authority: every action stays bound to the role and to the tenants a caller holds.',
    sources: [
      {
        file: PORTAL_GUIDE,
        heading: 'What each role reads',
        quote: 'Reading wide gives no authority: every action stays bound to the role and to the tenants',
      },
    ],
  },
  {
    id: 'unmapped-user-refused',
    text: 'A signed-in user who belongs to no mapped group is refused.',
    sources: [
      {
        file: PORTAL_GUIDE,
        heading: 'Personas and roles',
        quote: 'A signed-in user who belongs to no mapped group is refused.',
      },
    ],
  },
  {
    id: 'risk-level-not-a-score',
    text: 'The risk level is a fixed table of rules and not a score, and the page of every agent lists its reasons.',
    sources: [
      {
        file: PORTAL_GUIDE,
        heading: 'Inventory and risk level',
        quote: 'The risk level (low, medium, high, critical) is not a score.',
      },
    ],
  },
];

const NOT_VALIDATED: Source = { file: PORTAL_EVIDENCE_OPEN_ITEMS, heading: PORTAL_NOT_VALIDATED_HEADING };

/**
 * What the latest evidence record lists as not validated, item for item and in
 * its order. projects.test.ts fails when the record's list and this one differ
 * in length, so an item cannot be dropped here or added there unseen.
 */
export const portalNotValidated: PortalStatement[] = [
  {
    id: 'tenant-tag-guard-beyond-one-attachment',
    text: "The tenant-tag guard beyond the one attachment that was run: any Region other than eu-west-1, how soon a new session is bound after an attachment, an attachment that stays in an account with real tenant deployments, a harness and IAM users beyond the cases that were sent, and an attachment through the management stage itself. The guard was attached once, to one shared account, for 37 minutes 6 seconds.",
    sources: [
      { ...NOT_VALIDATED, quote: '- The tenant-tag guard beyond the one attachment that was run: any Region' },
      {
        file: PORTAL_EVIDENCE_OPEN_ITEMS,
        heading: 'What the attachment run does not show',
        quote: '- How soon a new session is bound after an attachment. None was made in the',
      },
    ],
  },
  {
    id: 'entra-sign-in',
    text: 'Microsoft Entra ID sign-in. It stays on unit and conformance tests, by a decision of the owner of the Blueprint.',
    sources: [{ ...NOT_VALIDATED, quote: '- Microsoft Entra ID sign-in: unit and conformance tests only, by a decision' }],
  },
  {
    id: 'billed-cost-tagged-spend',
    text: 'Billed cost with tagged spend: an allocation by tag, and the billed figure of an agent. The cost allocation tags were activated on 2026-11-29, and no cost carried a tag value at the final gate.',
    sources: [{ ...NOT_VALIDATED, quote: "- Billed cost with tagged spend: an allocation by tag, and an agent's billed" }],
  },
  {
    id: 'release-approval-workload-pipeline',
    text: 'Release approval on a Workload pipeline of the Blueprint. The live check ran against a fixture pipeline that deploys nothing. On 2026-12-05 the fixture also held one step the portal does not decide and, for one run on each build of that day, the mark of a pipeline that takes its approval only with a release receipt. Not run: any of the manual approvals of a Workload pipeline that the portal does not decide, a pipeline with a real canary, and an approval given through the portal that a real canary then refuses.',
    sources: [{ ...NOT_VALIDATED, quote: '- Release approval on a Workload pipeline of the blueprint. The release check' }],
  },
  {
    id: 'status-change-further-attempts',
    text: "The further attempts of a status change that the registry answers with a conflict. The registry answered one conflict among 259 status changes, and one cannot be brought about at will. The attempts rest on the API's tests, which answer each call from a script in place of the registry.",
    sources: [
      { ...NOT_VALIDATED, quote: '- The further attempts of a status change that the registry answers with a' },
      {
        file: PORTAL_EVIDENCE_OPEN_ITEMS,
        heading: 'The conflict that the gate on `061831e` met, and the further attempts',
        quote: 'them. The further attempts have not run against the registry. A search of the',
      },
    ],
  },
  {
    id: 'proposals-policy-mode-and-removal',
    text: 'Change proposals for the policy mode with their promotion check, and the removal of a tool. The live check proposes the addition of a tool.',
    sources: [{ ...NOT_VALIDATED, quote: '- Change proposals for the policy mode with their promotion check, and the' }],
  },
  {
    id: 'sweep-over-ended-sessions',
    text: 'A sweep over many thousands of ended sessions in the eight-hour window. The reach of one sweep is derived from the measured rate.',
    sources: [{ ...NOT_VALIDATED, quote: '- A sweep over many thousands of ended sessions in the eight-hour window. The' }],
  },
  {
    id: 'production-pipeline-rollback',
    text: 'A production deployment, a deployment from a pipeline, and a rollback.',
    sources: [{ ...NOT_VALIDATED, quote: '- A production deployment, a deployment from a pipeline, and a rollback.' }],
  },
];

/** Where the full lists are. */
export const portalLimitsPointer = {
  text: 'The guide keeps every known limit of the portal in one place, and the README lists what is outside the envelope.',
  sources: [
    { file: PORTAL_GUIDE, heading: 'Known limits', quote: 'Everything this release leaves open, in one place, by area.' },
    {
      file: BLUEPRINT_README_PATH,
      heading: 'Outside the current envelope',
      quote: 'Agent Factory Portal: a production deployment, any Region other than `eu-west-1`',
    },
  ] satisfies Source[],
};

/* ------------------------------------------------------------------ what it is for, the roles, three views */

/** The small label above the section title. The Home story carries the same words for the Blueprint. */
export const portalEyebrow = 'Operate the fleet';

/**
 * What the portal is for. It must not say that every role reads the whole fleet: by default the
 * four central roles do, and every other role reads the tenants its groups hold.
 */
export const portalPurpose = {
  text: 'It gives the people who operate a fleet one inventory of every agent in the organization, with its state, its owner and its risk level. What a person reads there depends on the role: by default the four central roles read the fleet, and every other role reads the tenants its groups hold.',
  sources: [
    {
      file: PORTAL_GUIDE,
      heading: 'Why it exists',
      quote: 'One inventory of every agent in the organization with its state, owner and risk level',
    },
    {
      file: PORTAL_GUIDE,
      heading: 'What each role reads',
      quote: 'the four central roles read the fleet, and every other role reads the tenants its groups hold',
    },
  ] satisfies Source[],
};

/**
 * The three rules that keep central visibility from becoming central write access, by their ids in
 * `portalRules`. The section shows them first; the full list below it stays as it is.
 */
export const PORTAL_RULES_FIRST = ['no-cell-mutation', 'descriptor-not-change', 'reading-wide-no-authority'] as const;

export const portalRulesFirstTitle = 'Why reading everything changes nothing';

/** The rules of `PORTAL_RULES_FIRST`, in that order. */
export function portalRulesFirst(): PortalStatement[] {
  return PORTAL_RULES_FIRST.map((id) => {
    const rule = portalRules.find((entry) => entry.id === id);
    if (!rule) throw new Error(`No portal rule with id "${id}"`);
    return rule;
  });
}

/** An opt-in of the portal that gives roles a decision. */
export type PortalOptIn = 'governed-actions' | 'containment' | 'release-approval' | 'change-proposals';

/** The name of each opt-in, as the guide's headings give it. */
export const PORTAL_OPT_IN_LABELS: Record<PortalOptIn, string> = {
  'governed-actions': 'Governed registration and approval',
  containment: 'Incident containment',
  'release-approval': 'Release approval',
  'change-proposals': 'Change proposals',
};

/** What a role may decide where one opt-in is on. */
export interface PortalDecision {
  optIn: PortalOptIn;
  /** The cells of the guide's table for the role, in words. */
  text: string;
  /** The row or rows of the guide's table. */
  sources: Source[];
}

/** One role of the portal, as the guide's tables give it. */
export interface PortalRole {
  /** The role's name in the portal. */
  id: 'platform' | 'security' | 'sre' | 'finops' | 'approver' | 'developer' | 'readonly';
  /** The persona the guide names for the role. */
  persona: string;
  /** What the role reads by default, in the guide's words. */
  reads: string;
  /** The role's row in the guide's table of roles. */
  source: Source;
  /** What the role may decide, one entry for each opt-in that gives it a decision. Empty when none does. */
  decisions: PortalDecision[];
}

const ROLES_HEADING = 'Personas and roles';
const DECIDE_HEADING = 'What each role may decide';
const FLEET = 'The fleet';
const OWN_TENANTS = "The tenants of the caller's groups";

const ROW_REGISTRAR_AND_APPROVER: Source = {
  file: PORTAL_GUIDE,
  heading: DECIDE_HEADING,
  quote: '| `platform` | yes | yes | every tenant |',
};
const ROW_REGISTRAR: Source = {
  file: PORTAL_GUIDE,
  heading: DECIDE_HEADING,
  quote: "| `developer` | yes | no | tenants of the user's groups |",
};
const ROW_APPROVER: Source = {
  file: PORTAL_GUIDE,
  heading: DECIDE_HEADING,
  quote: "| `approver`, `security` | no | yes | tenants of the user's groups |",
};
const ROW_CONTAIN_AND_RELEASE: Source = {
  file: PORTAL_GUIDE,
  heading: DECIDE_HEADING,
  quote: "| `security`, `platform` | yes | yes | Holds the agent's tenant (`platform` holds every tenant).",
};
const ROW_CONTAIN_ONLY: Source = {
  file: PORTAL_GUIDE,
  heading: DECIDE_HEADING,
  quote: "| `sre` | yes | no | Holds the agent's tenant |",
};
const ROW_RELEASE_APPROVAL: Source = {
  file: PORTAL_GUIDE,
  heading: DECIDE_HEADING,
  quote: '| `approver`, `security`, `platform` | yes | yes | Holds the tenant of every cell that names the pipeline',
};
const ROW_PROPOSE_POLICY_MODE: Source = {
  file: PORTAL_GUIDE,
  heading: DECIDE_HEADING,
  quote: "| The policy mode of a Workstream's Tool Gateways | `security`, `platform` | `security`, `platform` |",
};
const ROW_PROPOSE_TOOLS: Source = {
  file: PORTAL_GUIDE,
  heading: DECIDE_HEADING,
  quote: '| The tools a Workstream subscribes to | `developer`, `platform` | `approver`, `security`, `platform` |',
};

const CONTAINS_AND_RELEASES = 'Contains an agent and releases one. The person who contained an agent cannot release it.';
const DECIDES_RELEASE = 'Approves or rejects a production release.';

/** The seven roles, in the order of the guide's table. */
export const portalRoles: PortalRole[] = [
  {
    id: 'platform',
    persona: 'Platform engineering',
    reads: FLEET,
    source: {
      file: PORTAL_GUIDE,
      heading: ROLES_HEADING,
      quote: '| `platform` | Platform engineering | `platform-engineering` | The fleet |',
    },
    decisions: [
      {
        optIn: 'governed-actions',
        text: 'Registrar and approver of records, for every tenant.',
        sources: [ROW_REGISTRAR_AND_APPROVER],
      },
      { optIn: 'containment', text: CONTAINS_AND_RELEASES, sources: [ROW_CONTAIN_AND_RELEASE] },
      { optIn: 'release-approval', text: DECIDES_RELEASE, sources: [ROW_RELEASE_APPROVAL] },
      {
        optIn: 'change-proposals',
        text: "Proposes and decides a change of a policy mode or of a Workstream's tools.",
        sources: [ROW_PROPOSE_POLICY_MODE, ROW_PROPOSE_TOOLS],
      },
    ],
  },
  {
    id: 'security',
    persona: 'Security and risk',
    reads: FLEET,
    source: {
      file: PORTAL_GUIDE,
      heading: ROLES_HEADING,
      quote: '| `security` | Security and risk | `security-and-risk` | The fleet |',
    },
    decisions: [
      { optIn: 'governed-actions', text: 'Approver of records.', sources: [ROW_APPROVER] },
      { optIn: 'containment', text: CONTAINS_AND_RELEASES, sources: [ROW_CONTAIN_AND_RELEASE] },
      { optIn: 'release-approval', text: DECIDES_RELEASE, sources: [ROW_RELEASE_APPROVAL] },
      {
        optIn: 'change-proposals',
        text: "Proposes and decides a change of a policy mode, and decides a change of a Workstream's tools.",
        sources: [ROW_PROPOSE_POLICY_MODE, ROW_PROPOSE_TOOLS],
      },
    ],
  },
  {
    id: 'sre',
    persona: 'Platform SRE',
    reads: FLEET,
    source: {
      file: PORTAL_GUIDE,
      heading: ROLES_HEADING,
      quote: '| `sre` | Platform SRE | `platform-sre` | The fleet |',
    },
    decisions: [
      { optIn: 'containment', text: 'Contains an agent, and does not release one.', sources: [ROW_CONTAIN_ONLY] },
    ],
  },
  {
    id: 'finops',
    persona: 'FinOps',
    reads: FLEET,
    source: {
      file: PORTAL_GUIDE,
      heading: ROLES_HEADING,
      quote: '| `finops` | FinOps | `finops` | The fleet |',
    },
    decisions: [],
  },
  {
    id: 'approver',
    persona: 'Human approvers',
    reads: OWN_TENANTS,
    source: {
      file: PORTAL_GUIDE,
      heading: ROLES_HEADING,
      quote: "| `approver` | Human approvers | `human-approvers` | The tenants of the caller's groups |",
    },
    decisions: [
      { optIn: 'governed-actions', text: 'Approver of records.', sources: [ROW_APPROVER] },
      { optIn: 'release-approval', text: DECIDES_RELEASE, sources: [ROW_RELEASE_APPROVAL] },
      { optIn: 'change-proposals', text: "Decides a change of a Workstream's tools.", sources: [ROW_PROPOSE_TOOLS] },
    ],
  },
  {
    id: 'developer',
    persona: 'Product and domain teams',
    reads: OWN_TENANTS,
    source: {
      file: PORTAL_GUIDE,
      heading: ROLES_HEADING,
      quote: "| `developer` | Product and domain teams | `product-teams` | The tenants of the caller's groups |",
    },
    decisions: [
      { optIn: 'governed-actions', text: 'Registrar of records.', sources: [ROW_REGISTRAR] },
      { optIn: 'change-proposals', text: "Proposes a change of a Workstream's tools.", sources: [ROW_PROPOSE_TOOLS] },
    ],
  },
  {
    id: 'readonly',
    persona: 'Read-only access',
    reads: `${OWN_TENANTS}; the fleet for a group mapped to "*"`,
    source: {
      file: PORTAL_GUIDE,
      heading: ROLES_HEADING,
      quote: "| `readonly` | Read-only access | `portal-readonly` | The tenants of the caller's groups",
    },
    decisions: [],
  },
];

/** What holds for every decision of every role. */
export const portalRolesNote = {
  text: 'A decision needs its opt-in, and it is for the tenants a caller holds. Where a second person has to decide, the person who registered, contained or proposed cannot be that person, whatever their role.',
  sources: [
    {
      file: PORTAL_GUIDE,
      heading: DECIDE_HEADING,
      quote: 'With governed actions on, roles also carry authorities, for the tenants the tenant map gives their groups:',
    },
    {
      file: PORTAL_GUIDE,
      heading: DECIDE_HEADING,
      quote: 'The person who made a proposal cannot decide it, whatever their role',
    },
  ] satisfies Source[],
};

/** One line of an illustrated view: a name and, where the guide gives one, what it means. */
export interface PortalViewLine {
  name: string;
  meaning?: string;
}

/** One group of lines in an illustrated view. */
export interface PortalViewPart {
  title: string;
  lines: PortalViewLine[];
  /** A sentence under the lines. */
  note?: string;
  /** True when the lines are short names, drawn side by side. */
  compact?: boolean;
}

/** A view of the portal, drawn from what the guide says it holds. */
export interface PortalView {
  id: 'inventory' | 'access' | 'release';
  /** The guide's name of the view. */
  title: string;
  /** What the view is for, in one sentence. */
  text: string;
  parts: PortalViewPart[];
  sources: Source[];
}

/** Under every drawing: what it is and what it is not. */
export const portalViewsNote =
  'Each drawing is an illustration. It lists what the view holds, in the words of the guide, and is not a picture of a running portal. What was validated of each view is in the envelope below.';

export const portalViewsTitle = 'Three views, as the guide describes them';

/** The three views the section draws. */
export const portalViews: PortalView[] = [
  {
    id: 'inventory',
    title: 'Inventory',
    text: 'Every agent is in exactly one state, carries five flags and has a risk level that can be explained.',
    parts: [
      {
        title: 'State',
        lines: [
          {
            name: 'Registered and detected',
            meaning: 'A registration exists and its Runtime is seen by a cell reader or by organization detection',
          },
          { name: 'Registered only', meaning: 'A registration exists and no source sees a Runtime for it' },
          { name: 'Detected only', meaning: 'A Runtime exists and nobody registered it' },
        ],
      },
      {
        title: 'Flags',
        compact: true,
        lines: [
          { name: 'Unmanaged' },
          { name: 'Ownerless' },
          { name: 'Review overdue' },
          { name: 'Inactive' },
          { name: 'Contained' },
        ],
        note: 'Each is true, false or unknown.',
      },
      {
        title: 'Risk level',
        compact: true,
        lines: [{ name: 'Low' }, { name: 'Medium' }, { name: 'High' }, { name: 'Critical' }],
        note: "The level is no score: every agent's page lists the reasons for it.",
      },
    ],
    sources: [
      {
        file: PORTAL_GUIDE,
        heading: 'Inventory and risk level',
        quote: '| Registered and detected | A registration exists and its Runtime is seen by a cell reader or by organization detection',
      },
      {
        file: PORTAL_GUIDE,
        heading: 'Inventory and risk level',
        quote: '| Registered only | A registration exists and no source sees a Runtime for it |',
      },
      {
        file: PORTAL_GUIDE,
        heading: 'Inventory and risk level',
        quote: '| Detected only | A Runtime exists and nobody registered it |',
      },
      {
        file: PORTAL_GUIDE,
        heading: 'Inventory and risk level',
        quote: 'Each agent carries five flags, each true, false or unknown: unmanaged (no approved registration), ownerless',
      },
      {
        file: PORTAL_GUIDE,
        heading: 'Inventory and risk level',
        quote: "Every agent's page lists its reasons, so the level can always be explained.",
      },
    ],
  },
  {
    id: 'access',
    title: 'Access graph',
    text: 'Who owns an agent, which Tool Gateways it is linked to, and what the policy engine of each decides for its calls.',
    parts: [
      {
        title: 'From owner to tool',
        lines: [
          { name: 'Owner group', meaning: 'to agent' },
          { name: 'Agent', meaning: 'to Tool Gateway' },
          { name: 'Tool Gateway', meaning: 'with whether a policy engine is attached' },
        ],
      },
      {
        title: 'Effective access per tool',
        lines: [
          { name: 'What the policy engine decides for a call by this agent' },
          { name: 'While the engine only logs: what it would decide if it enforced' },
        ],
        note: 'It is one layer of what decides a call. What could not be worked out reads "Not known", never "Denied".',
      },
    ],
    sources: [
      {
        file: PORTAL_GUIDE,
        heading: 'What the portal reads',
        quote: '| Access graph | Owner group to agent, agent to Tool Gateway, with whether a policy engine is attached |',
      },
      {
        file: PORTAL_GUIDE,
        heading: 'Policy views',
        quote: "what the gateway's policy engine decides for a call by this agent, and, while the engine only logs",
      },
      {
        file: PORTAL_GUIDE,
        heading: 'Policy views',
        quote: 'What could not be worked out reads "Not known", never "Denied".',
      },
    ],
  },
  {
    id: 'release',
    title: 'Release evidence',
    text: 'With release approval, the production approval that waits is answered beside the evidence of the release.',
    parts: [
      {
        title: 'The approval that waits',
        lines: [
          { name: 'The action and its stage' },
          { name: 'The pipeline' },
          { name: 'The execution' },
          { name: 'Since when it waits' },
        ],
      },
      {
        title: 'The evidence of the release',
        lines: [
          { name: 'The revision the execution releases' },
          { name: 'The evaluation gate of that execution' },
          { name: "The agent's registration, risk level and containment" },
          { name: 'The changes approved for its Workstream during the past 30 days' },
          { name: 'A list of what the evidence does not hold' },
        ],
        note: 'The evidence carries a SHA-256 of itself, which is recorded with the decision. Approve and Reject take a reason of 10 to 500 characters.',
      },
    ],
    sources: [
      {
        file: PORTAL_GUIDE,
        heading: 'Release approval',
        quote: 'The approval that waits: the action and its stage, the pipeline, the execution, and since when it waits.',
      },
      {
        file: PORTAL_GUIDE,
        heading: 'Release approval',
        quote: "the revision the execution releases, the evaluation gate of that execution, the agent's registration, risk level",
      },
      {
        file: PORTAL_GUIDE,
        heading: 'Release approval',
        quote: 'it carries a SHA-256 of itself, which is recorded with the decision',
      },
      {
        file: PORTAL_GUIDE,
        heading: 'Release approval',
        quote: 'Approve and Reject take a reason of 10 to 500 characters.',
      },
    ],
  },
];
