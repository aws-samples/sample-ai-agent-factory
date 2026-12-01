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
 * publishes is the one made from commit dc8da49; a run on the earlier commit
 * 4b082b8 that was not repeated is named as such (projects.test.ts holds the
 * rows that state a validation to that).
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
/** The commit whose build the branch publishes, as the README, the guide and the latest record name it. */
export const PORTAL_PUBLISHED_BUILD = 'dc8da49';
/** The earlier commit on whose build four runs were made that were not repeated on the published build. */
export const PORTAL_EARLIER_BUILD = '4b082b8';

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
      value: `The build made from commit ${PORTAL_PUBLISHED_BUILD}. Both application bundles were built from a clean checkout of that commit, and the deployed portal was updated to it. Every line of the validated list in the README names the commit whose build its run was made on, or says that its record names none.`,
      source: {
        ...ENVELOPE,
        quote: 'The build this branch publishes is the one made from commit `dc8da49` of this repository',
      },
      evidence: [
        {
          file: PORTAL_EVIDENCE_OPEN_ITEMS,
          quote: 'build this branch publishes: the build of commit `dc8da49`, which this record',
        },
      ],
    },
  },
  {
    label: 'Validated in',
    fact: {
      value:
        'One nonproduction environment in eu-west-1, with the edge stage in us-east-1. Recorded from 2026-11-27 to 2026-11-30 in three evidence records.',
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
          quote: 'Recorded 2026-11-29 and 2026-11-30. Region `eu-west-1` (edge stage in',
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
      value: `Amazon Cognito user pool with local users and TOTP. Workforce sign-in over SAML through AWS IAM Identity Center, on a second environment, on the builds of commits ${PORTAL_EARLIER_BUILD} and ${PORTAL_PUBLISHED_BUILD}. Microsoft Entra ID is covered by unit and conformance tests and is not validated live.`,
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
      value: `The pages read a snapshot that a scheduled collector stores, so no request to the portal reaches AWS Cost Explorer. On the build of commit ${PORTAL_PUBLISHED_BUILD} the totals of an account equaled what AWS Cost Explorer answers when it is asked directly. An allocation by tag is not validated: the cost allocation tags were activated on 2026-11-29, and no cost carried a tag value at the final run.`,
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
          heading: PORTAL_NOT_VALIDATED_HEADING,
          quote: 'figure. The cost allocation tags were activated on 2026-11-29, and no cost',
        },
      ],
    },
  },
  {
    label: 'Release approval (opt-in)',
    fact: {
      value: `A person who may decide it answers the production approval of the Workload pipeline of a cell in the portal, with the evidence of the release beside it. The pipeline deploys; the portal hands over the decision and records who took it. Validated on the build of commit ${PORTAL_PUBLISHED_BUILD} against a fixture pipeline that deploys nothing, and not on a Workload pipeline of the Blueprint.`,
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
          heading: PORTAL_NOT_VALIDATED_HEADING,
          quote: '- Release approval on a Workload pipeline of the blueprint. The release check',
        },
      ],
    },
  },
  {
    label: 'Change proposals (opt-in)',
    fact: {
      value: `One person proposes a change to the policy mode of the Tool Gateways of a Workstream or to the tools it subscribes to, and a second person decides it. An approval yields a change descriptor and nothing else. Validated on the build of commit ${PORTAL_PUBLISHED_BUILD} for the addition of a tool.`,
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
          heading: PORTAL_NOT_VALIDATED_HEADING,
          quote: '- Change proposals for the policy mode with their promotion check, and the',
        },
      ],
    },
  },
  {
    label: 'Tenant-tag guard (opt-in)',
    fact: {
      value:
        'A service control policy for accounts that several tenants share. Its statements were measured four times as the identity policy of probe roles and corrected to the set of the fourth measurement, in which every request was answered as intended. Its attachment has not been validated yet: it has not been attached to any account.',
      source: {
        file: PORTAL_GUIDE,
        heading: 'Accounts shared by several tenants',
        quote: '**The statements of the guard are the set that was measured, and its attachment has not been validated yet.**',
      },
      evidence: [
        {
          file: PORTAL_EVIDENCE_OPEN_ITEMS,
          heading: 'The tenant-tag guard, measured before any attachment',
          quote: 'The guard has not been attached to any account at any time, and the portal has',
        },
        {
          file: PORTAL_EVIDENCE_OPEN_ITEMS,
          heading: 'The fourth measurement, the statements the repository holds now',
          quote: '21:59 to 23:25 UTC. This run is of no build either: it was made of statements',
        },
        {
          file: PORTAL_EVIDENCE_OPEN_ITEMS,
          heading: 'Not validated yet',
          quote: 'measurement. The attachment has not been validated yet.',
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
      value: `On the build of commit ${PORTAL_PUBLISHED_BUILD}: the six earlier live modules passed again through the distribution with the caller key, 88 passed and 2 opt-in checks skipped; the five feature modules passed 22 checks and 3 were skipped; the cost module passed 8 of 8, the release approval module 11 of 11, and the change proposals module 8 with 1 skipped. The edge module passed 9 of its 10 checks, and the tenth failed on a defect of the check.`,
      source: {
        file: PORTAL_EVIDENCE_OPEN_ITEMS,
        heading: 'Checks',
        quote: 'On the final build the six modules passed 88 checks again, and the same 2 opt-in checks were skipped',
      },
      evidence: [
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
    label: 'Runs not repeated on that build',
    fact: {
      value: `Four runs were made on the build of commit ${PORTAL_EARLIER_BUILD} and not repeated on ${PORTAL_PUBLISHED_BUILD}: the dead-letter path of the sweep queue with the backlog alarm, a Runtime with 2,200 live sessions, a rotation of the origin secret, and the flood at 50 requests a second. Between the two commits the sweeper, the sweep rules, the containment flow and rules, the sweep queue code, the cell roles, the gateway authorizer module, the token verification, the origin secret construct and the edge web ACL construct did not change.`,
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
    id: 'tenant-tag-guard-attached',
    text: 'The tenant-tag guard attached to a shared account as a service control policy, and the portal reporting that account as verified. Its statements were measured four times as the identity policy of probe roles and corrected to the set of the fourth measurement, and the attachment has not been validated yet.',
    sources: [{ ...NOT_VALIDATED, quote: '- The tenant-tag guard attached to a shared account as a service control' }],
  },
  {
    id: 'entra-sign-in',
    text: 'Microsoft Entra ID sign-in. It stays on unit and conformance tests, by a decision of the owner of the Blueprint.',
    sources: [{ ...NOT_VALIDATED, quote: '- Microsoft Entra ID sign-in: unit and conformance tests only, by a decision' }],
  },
  {
    id: 'billed-cost-tagged-spend',
    text: 'Billed cost with tagged spend: an allocation by tag, and the billed figure of an agent. The cost allocation tags were activated on 2026-11-29, and no cost carried a tag value at the final run.',
    sources: [{ ...NOT_VALIDATED, quote: "- Billed cost with tagged spend: an allocation by tag, and an agent's billed" }],
  },
  {
    id: 'release-approval-workload-pipeline',
    text: 'Release approval on a Workload pipeline of the Blueprint. The live check ran against a fixture pipeline that deploys nothing.',
    sources: [{ ...NOT_VALIDATED, quote: '- Release approval on a Workload pipeline of the blueprint. The release check' }],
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
