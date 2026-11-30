/**
 * Sourced content for the "Agent Factory Portal (opt-in)" section of the
 * Blueprint project page: what the portal is, the envelope it was validated
 * in, the operating-model rules it keeps, and what is not validated live.
 *
 * Pure data. Every `quote` is a verbatim, single-line substring of the cited
 * file (20 to 120 characters) and every `heading` is a real heading of it
 * (checked by projects.test.ts). The envelope is narrower than the
 * Blueprint's own: the values here say only what the README subsection
 * "Agent Factory Portal envelope (opt-in)" and the three evidence records say.
 */
import type { Fact, Source } from '../facts';
import { BLUEPRINT, BLUEPRINT_README_PATH } from './blueprint-golden-paths';

/** The operator guide. */
export const PORTAL_GUIDE = `${BLUEPRINT}/docs/AGENT_FACTORY_PORTAL.md`;
/** Evidence record: the read-only milestone, and governed registration and approval. */
export const PORTAL_EVIDENCE_READ_ONLY = `${BLUEPRINT}/docs/evidence/agent-factory-portal-read-only-milestone.md`;
/** Evidence record: inventory, containment and life after approval. */
export const PORTAL_EVIDENCE_CONTAINMENT = `${BLUEPRINT}/docs/evidence/agent-factory-portal-inventory-and-containment.md`;
/** Evidence record: the items the second record left open. */
export const PORTAL_EVIDENCE_OPEN_ITEMS = `${BLUEPRINT}/docs/evidence/agent-factory-portal-open-items.md`;
/** The portal's two applications (API and web). */
export const PORTAL_APPS_DIR = `${BLUEPRINT}/apps/agent-factory-portal`;

/** README subsection that states the portal's own envelope. */
export const PORTAL_ENVELOPE_HEADING = 'Agent Factory Portal envelope (opt-in)';
/** Fragment of that subsection on the rendered README page. */
export const PORTAL_ENVELOPE_ANCHOR = 'agent-factory-portal-envelope-opt-in';
/** Heading of the record's own list of what is not validated. */
export const PORTAL_NOT_VALIDATED_HEADING = 'Not validated yet';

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
        'Opt-in and read-only by default. Governed registration and approval, incident containment and two further reads per cell are opt-ins of their own.',
      source: {
        file: PORTAL_GUIDE,
        quote: 'The portal is read-only by default: the agent inventory, assurance and operations views, and the governance catalog.',
      },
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
        'By operators, one stage at a time: the portal stage and the stages of the cell account through CloudFormation execution roles that hold only the rendered documents, and the two Registry stages with operator credentials. The Platform and Workload pipelines deployed no portal stage.',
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
      value:
        'Amazon Cognito user pool with local users and TOTP. Workforce sign-in over SAML through AWS IAM Identity Center, on a second environment. Microsoft Entra ID is covered by unit and conformance tests and is not validated live.',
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
        'The portal states about 90 seconds for a contain to close and about 5 minutes for a release to reopen, from measurements on a live Runtime.',
      source: {
        file: PORTAL_GUIDE,
        heading: 'Incident containment',
        quote: 'The portal therefore says "within about 90 seconds" for a contain and "about 5 minutes" for a release.',
      },
    },
  },
  {
    label: 'Separation of duties',
    fact: {
      value: 'The person who submitted a record cannot decide it, and the person who contained an agent cannot release it.',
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
      ],
    },
  },
  {
    label: 'A change that starts in the portal',
    fact: {
      value:
        'Leaves it as a descriptor for a pull request. The portal holds no repository credential and opens no pull request.',
      source: {
        file: PORTAL_GUIDE,
        quote: 'The portal holds no repository credential and opens no pull request',
      },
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
      value:
        'The six earlier live modules, run again through the distribution with the caller key: 88 passed and 2 opt-in checks were skipped. The edge module passed 10 of 10.',
      source: {
        file: PORTAL_EVIDENCE_OPEN_ITEMS,
        heading: 'Checks',
        quote: '88 passed, 2 opt-in checks skipped, through the distribution and with the caller key',
      },
      evidence: [
        {
          file: PORTAL_EVIDENCE_OPEN_ITEMS,
          quote: '`tests/integration/test_agent_factory_portal_edge.py` | | 10 of 10 passed',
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
    id: 'sweep-failure-and-alarms',
    text: 'The dead-letter path of the sweep queue, and both alarms notifying a topic.',
    sources: [{ ...NOT_VALIDATED, quote: '- The dead-letter path of the sweep queue, and both alarms notifying a topic.' }],
  },
  {
    id: 'thousands-of-sessions',
    text: 'A Runtime with thousands of live sessions.',
    sources: [{ ...NOT_VALIDATED, quote: '- A Runtime with thousands of live sessions. Not started.' }],
  },
  {
    id: 'tenant-tag-guard-attached',
    text: 'The tenant-tag guard attached to a shared account as a service control policy, and the portal reporting that account as verified.',
    sources: [{ ...NOT_VALIDATED, quote: '- The tenant-tag guard attached to a shared account as a service control' }],
  },
  {
    id: 'entra-sign-in',
    text: 'Microsoft Entra ID sign-in. It stays on unit and conformance tests, by a decision of the owner of the Blueprint.',
    sources: [{ ...NOT_VALIDATED, quote: '- Microsoft Entra ID sign-in: unit and conformance tests only, by a decision' }],
  },
  {
    id: 'origin-secret-rotation',
    text: 'A rotation of the origin secret on a deployed stack.',
    sources: [{ ...NOT_VALIDATED, quote: '- A rotation of the origin secret (generation 1 to 2) on a deployed stack.' }],
  },
  {
    id: 'work-in-progress',
    text: 'Cost, release approval and proposals, which were being implemented when the record was written.',
    sources: [{ ...NOT_VALIDATED, quote: '- Cost, release approval and proposals. They were being implemented.' }],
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
