/**
 * The idea on one page: a brief for the person who decides whether a team gets the time.
 *
 * The brief adds nothing to what the site says elsewhere. A row is put together from text that
 * another content module holds with its sources (the three questions, the picture, the routes, the
 * projects), or it restates a line of the root README and carries that line as its source. Every
 * row names the place on this site that says the same at length. So a change there changes the
 * brief, and `brief.test.ts` pins the sentences that come out, so that such a change is read once
 * more here.
 *
 * The brief carries no figure: a figure of this site comes with a source and often with a note,
 * and a sheet of paper has room for neither.
 *
 * Pure data: no React, no imports from components or pages.
 */
import { adoptionRoutes, listPhrase } from './adoptionRoutes';
import { projects } from './data';
import type { Source } from './facts';
import { SITE_URL } from './links';
import { picture, pictureUses, platformQuestions } from './platformPicture';
import { ADOPT_PATH, PATHS, SELF_CHECK_PATH } from '../paths';

const ROOT_README = 'README.md';

export const briefTitle = 'The idea on one page';

export const briefLead =
  'For the person who decides whether a team gets the time. Seven lines, and each one leads to the page that says it at length, with its sources.';

/** The line above the rows on the sheet: what the sheet is, for a reader who holds only the paper. */
export const briefKicker = 'The idea on one page';

/** A link from a row to a page of this site, or to a part of one. */
export interface BriefLink {
  label: string;
  to: string;
}

/** One entry of a list inside a row. */
export interface BriefItem {
  /** A name in front of the text, where the entry has one. */
  name?: string;
  text: string;
}

export type BriefRowId = 'problem' | 'approach' | 'place' | 'routes' | 'repository' | 'limits' | 'next';

/** One row of the brief. */
export interface BriefRow {
  id: BriefRowId;
  label: string;
  text: string;
  /** A short list under the text. */
  items?: BriefItem[];
  /** True when the order of the list is part of what it says. */
  ordered?: boolean;
  /** Where this site says it at length. */
  more: BriefLink[];
  /** The lines of the root README that a row restates. A row made of other modules' text has none of its own. */
  sources?: Source[];
}

/** "Production readiness" as it reads inside a sentence. */
function inSentence(title: string): string {
  return title.charAt(0).toLowerCase() + title.slice(1);
}

const questions = listPhrase(platformQuestions.map((question) => inSentence(question.title)));
const uses = listPhrase(pictureUses.map((use) => inSentence(use.title)));

/** The parts of the platform, in the words of the picture: a test holds that the picture still lists them so. */
export const BRIEF_PLATFORM_PARTS =
  'gateways for models and tools, a runtime, identity, registries, policy, delivery, observability and cost attribution';

export const briefRows: BriefRow[] = [
  {
    id: 'problem',
    label: 'The problem',
    text: `Pilots rarely stall on the model. They stall on three questions that every agent raises again: ${questions}.`,
    more: [{ label: 'Why the platform comes first', to: `${PATHS.conceptsAgentFactory}#platform-first` }],
  },
  {
    id: 'approach',
    label: 'The approach',
    text: `Build the shared layer once and govern it in one place: ${BRIEF_PLATFORM_PARTS}. Every new agent begins with what is already there.`,
    more: [{ label: 'Capability contracts', to: PATHS.conceptsCapabilityContracts }],
  },
  {
    id: 'place',
    label: 'Where it sits',
    text: `${picture.heading.lines[0].replace(/\.$/, '')}: ${uses}. ${picture.heading.lines[1]} Under it lies ${picture.data.line}. ${picture.security.text}`,
    more: [{ label: 'The Agent Factory concept', to: `${PATHS.conceptsAgentFactory}#concept` }],
  },
  {
    id: 'routes',
    label: 'Three routes',
    text: 'Three routes lead to the same contracts, and each names the project to start with. No route is final.',
    items: adoptionRoutes.map((route) => ({ text: route.name })),
    ordered: true,
    more: [{ label: 'The three routes', to: `${PATHS.whichProject}#by-route` }],
  },
  {
    id: 'repository',
    label: 'In the repository',
    text: 'Four samples, one for each stage of the journey. Each is self-contained and can be adopted on its own.',
    items: projects.map((project) => ({ name: project.shortName, text: project.tagline })),
    more: [{ label: 'The four projects', to: PATHS.projects }],
    sources: [
      {
        file: ROOT_README,
        heading: 'What This Is',
        quote: 'Each project is self-contained with its own deployment instructions and can be adopted independently.',
      },
    ],
  },
  {
    id: 'limits',
    label: 'What it is not',
    text: 'Sample code. Not an AWS service, not a security-reviewed product and not a compliance attestation. Each project states what was tested, and where its support ends.',
    more: [{ label: 'Support envelope', to: PATHS.referenceSupportEnvelope }],
    sources: [
      {
        file: ROOT_README,
        heading: 'What This Is',
        quote: 'Not an AWS service, AppSec-reviewed product, or compliance attestation.',
      },
      {
        file: ROOT_README,
        heading: 'Support Envelope',
        quote: 'Each project documents its tested regions, prerequisites, and known limitations.',
      },
    ],
  },
  {
    id: 'next',
    label: 'The next step',
    text: 'Choose a route, tick the self-check, and deploy one project in an account that you can delete afterwards.',
    more: [
      { label: 'Production readiness self-check', to: SELF_CHECK_PATH },
      { label: 'Four ways to adopt', to: ADOPT_PATH },
    ],
  },
];

/** The last lines of the sheet: the license, the README's own caution, and where the sheet comes from. */
export const briefFoot = {
  text: 'MIT-0 License. Bundled subprojects retain their own licenses. Review architecture, security, and costs before use.',
  sources: [
    { file: ROOT_README, heading: 'License', quote: 'MIT-0 License. See [LICENSE](LICENSE).' },
    { file: ROOT_README, heading: 'License', quote: 'Bundled subprojects retain their own licenses' },
    { file: ROOT_README, heading: 'What This Is', quote: 'Review architecture, security, and costs before use.' },
  ] satisfies Source[],
  /** In front of the address. */
  originLabel: 'Every line, with its sources:',
  /** The address of this site, for a reader who holds only the paper. */
  origin: SITE_URL,
  originSource: { file: ROOT_README, heading: 'Documentation Site', quote: SITE_URL } satisfies Source,
} as const;

/** Beside the sheet, and left out of the print: how the brief is meant to be used. */
export const briefUse = {
  title: 'Using the brief',
  points: [
    'Send it ahead of a first conversation, so that the hour goes to questions.',
    "Print it: the paper carries the sheet alone, without the site's frame.",
    'It holds no figure. The figures are on the pages it leads to, each with its source.',
  ],
} as const;

/** The label of the button that prints the sheet. */
export const BRIEF_PRINT_LABEL = 'Print the brief';
