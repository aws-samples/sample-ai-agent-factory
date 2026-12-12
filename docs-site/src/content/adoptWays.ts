/**
 * Four ways to adopt, and the five phases from a first assessment to a platform a team runs itself.
 *
 * Two kinds of text live here, and they follow the rules of `platformPicture.ts`.
 *
 * - Framing: the four ways, the five phases, what is done in a phase and when it counts as done.
 *   This is the site's proposal, as the three routes are. It names no price, no contract term and
 *   nobody's offering. A phase carries no number and names no project: it links to the places on
 *   this site where the controls it speaks of are shown with their sources.
 * - Statements about the repository: a way that says something about the samples carries
 *   `sources` whose `quote` is a verbatim substring of the cited repository file. `facts.test.ts`
 *   reads this module like every other content module, and `adoptWays.test.ts` holds the
 *   invariants of its shape.
 *
 * Pure data: no React, no imports from components or pages.
 */
import type { Source } from './facts';
import { ADOPT_PHASES_PATH, BRIEF_PATH, BUILD_DAY_PATH, PATHS, projectPath, SELF_CHECK_PATH } from '../paths';

const ROOT_README = 'README.md';
const WORKSHOP_README = 'workshop-building-agentic-ai-platform/README.md';

/** A link to a page of this site, or to a part of one. */
export interface AdoptLink {
  label: string;
  to: string;
}

/* ------------------------------------------------------------------ the four ways */

export type AdoptWayId = 'own' | 'workshop' | 'partner' | 'aws-team';

/** One way to take the samples up. */
export interface AdoptWay {
  id: AdoptWayId;
  title: string;
  /** Two sentences of this site. */
  text: string;
  /** Where the way begins on this site. */
  link: AdoptLink;
  /** The repository lines behind what the text says about the samples. Empty for a way that says nothing about them. */
  sources: Source[];
}

export const adoptTitle = 'Four ways to adopt';

export const adoptLead =
  'The code is the same on every one of them. Take the way that fits your team now. None of them rules out another one later.';

export const adoptWays: AdoptWay[] = [
  {
    id: 'own',
    title: 'On your own',
    text: 'Clone the repository, choose one project and deploy it in an account that you can delete afterwards. No project needs another one.',
    link: { label: 'First ten minutes by project', to: `${PATHS.start}#first` },
    sources: [
      {
        file: ROOT_README,
        heading: 'What This Is',
        quote: 'Each project is self-contained with its own deployment instructions and can be adopted independently.',
      },
    ],
  },
  {
    id: 'workshop',
    title: 'As a workshop or a build day',
    text: 'Take the Workshop at your own pace, or with your whole team in one day. Its page has an agenda for that day and a list for whoever runs it.',
    link: { label: 'Run it as a build day', to: BUILD_DAY_PATH },
    sources: [
      {
        file: WORKSHOP_README,
        heading: 'Running the workshop',
        quote: 'run it in your own AWS account with one deploy script.',
      },
    ],
  },
  {
    id: 'partner',
    title: 'With a delivery partner',
    text: 'Someone who has built such a platform before takes you from a first assessment to a platform that your own team runs. The five phases say what is done in each one, and when it counts as done.',
    link: { label: 'The five phases', to: ADOPT_PHASES_PATH },
    sources: [],
  },
  {
    id: 'aws-team',
    title: 'With your AWS team',
    text: 'When you already work with a team at AWS, send the one-page brief before the first conversation and bring what your self-check left open. The samples stay sample code. They are not an AWS service.',
    link: { label: 'The idea on one page', to: BRIEF_PATH },
    sources: [
      {
        file: ROOT_README,
        heading: 'What This Is',
        quote: 'Not an AWS service, AppSec-reviewed product, or compliance attestation.',
      },
    ],
  },
];

/** Says whose proposal the four ways are, and which of them the repository itself documents. */
export const adoptNote =
  "The four ways are this site's proposal. The repository documents the first two. The other two are about who works with you, not about the code.";

/* ------------------------------------------------------------------ the five phases */

export type AdoptPhaseId = 'assess' | 'foundation' | 'first-agent' | 'second-use-case' | 'operate';

/** One phase. */
export interface AdoptPhase {
  id: AdoptPhaseId;
  title: string;
  /** What is done in the phase. */
  work: string;
  /** When the phase counts as done. */
  done: string;
  /** Where this site shows what the phase is about. */
  links: AdoptLink[];
}

export const adoptPhasesTitle = 'The five phases';

export const adoptPhasesLead =
  "The order of the work is the same with a partner and without one. Each phase says what is done, and when it counts as done. The phases are this site's proposal. They describe work and hand-over, and nothing commercial.";

/** The label in front of the sentence that says when a phase is done. */
export const ADOPT_DONE_LABEL = 'Done when';

export const adoptPhases: AdoptPhase[] = [
  {
    id: 'assess',
    title: 'Assess',
    work: 'Choose a route with the team, and tick the self-check together.',
    done: 'The route is written down, and so is every statement the self-check left open.',
    links: [
      { label: 'The three routes', to: `${PATHS.whichProject}#by-route` },
      { label: 'Production readiness self-check', to: SELF_CHECK_PATH },
    ],
  },
  {
    id: 'foundation',
    title: 'Foundation',
    work: 'Set up the accounts, the guardrails, and the gateways for models and for tools.',
    done: 'A tool call that no policy allows is refused, and the record of it can be shown.',
    links: [
      { label: 'Capability matrix', to: `${PATHS.conceptsCapabilityContracts}#matrix` },
      { label: 'Security controls by layer', to: `${PATHS.referenceSecurity}#controls` },
    ],
  },
  {
    id: 'first-agent',
    title: 'First agent',
    work: 'Take one agent through the pipeline, with its evaluation results in front of the release.',
    done: 'Someone other than the author approved the release on its evidence, and a rollback was tried.',
    links: [{ label: 'How an agent is governed and observed', to: `${PATHS.conceptsAgentFactory}#governed` }],
  },
  {
    id: 'second-use-case',
    title: 'Second use case',
    work: 'Your own team ships a second agent on the same foundation, and whoever helped so far only watches.',
    done: 'Nothing in the shared layer was built again, and the cost of the second agent shows on its own.',
    links: [
      { label: 'Where cost sits', to: `${PATHS.costsAndCleanup}#where-cost-sits` },
      { label: 'One step further from each route', to: `${PATHS.conceptsCapabilityContracts}#routes` },
    ],
  },
  {
    id: 'operate',
    title: 'Operate',
    work: 'Run the agents as a fleet: one inventory, cost for each agent, and a drill in which one agent is stopped.',
    done: 'Your team has stopped an agent and released it again, without help.',
    links: [
      { label: 'Agent Factory Portal', to: `${projectPath('blueprint')}#agent-factory-portal` },
      { label: 'Support envelope', to: PATHS.referenceSupportEnvelope },
    ],
  },
];
