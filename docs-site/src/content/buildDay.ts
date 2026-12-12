/**
 * The Workshop with a team in one day: an agenda, a list for whoever runs the day, and the two
 * durations the Workshop's documents give for it.
 *
 * Nothing about the Workshop is typed here a second time. The agenda is the Workshop's longest
 * track as `tracks.ts` has it from the README, then Module 5 as the Workshop's guide has it. The
 * list for the day is made of facts that `facts.ts` already sources. The day itself, with its
 * last step, is this site's proposal, and the section says so.
 *
 * Pure data. Every `quote` is a verbatim substring of the cited repository file (checked by
 * buildDay.test.ts with the rules of facts.test.ts).
 */
import { facts, type Fact, type Source } from './facts';
import { WHAT_YOULL_BUILD, WORKSHOP_README_PATH, workshopModules } from './projects/workshop-modules';
import { workshopTracks, type WorkshopTrack } from './tracks';
import { PATHS, SELF_CHECK_PATH } from '../paths';

const WORKSHOP = 'workshop-building-agentic-ai-platform';
const WORKSHOP_GUIDE = `${WORKSHOP}/content/index.en.md`;
const WORKSHOP_INTRODUCTION = `${WORKSHOP}/content/introduction/index.en.md`;
const WORKSHOP_MODULE_5 = `${WORKSHOP}/content/module-5/index.en.md`;

export const buildDayTitle = 'Run it as a build day';

/** Says what the day is and whose idea it is. */
export const buildDayLead =
  "The Workshop with a whole team in one room, in one day. The agenda is the Workshop's longest track, module by module, and it ends with each team's own next step. The day is this site's proposal. Every module, duration and cost below is the Workshop's own.";

/** The number of the track the day follows, as the Workshop's README prints it. */
export const BUILD_DAY_TRACK_NUMBER: WorkshopTrack['number'] = 3;

/** The track the day follows. */
export function buildDayTrack(): WorkshopTrack {
  const track = workshopTracks.find((entry) => entry.number === BUILD_DAY_TRACK_NUMBER);
  if (!track) throw new Error(`no workshop track ${BUILD_DAY_TRACK_NUMBER}`);
  return track;
}

/** A link from a step of the day to a page of this site. */
export interface AgendaLink {
  label: string;
  to: string;
}

/** A step of the day. */
export interface AgendaItem {
  id: string;
  /** "Module 1", or the name of a step that is not a module. */
  name: string;
  title: string;
  /** One or two sentences. For a module, the Workshop's own line. */
  summary: string;
  /** A module of the Workshop, or the step this site adds at the end. */
  kind: 'module' | 'close';
  /** How long the step takes, where the Workshop says so. */
  time?: Fact;
  /** Where the line comes from. The last step is this site's and has none. */
  source?: Source;
  links?: AgendaLink[];
}

/** How long Module 1 takes. It is the one module the Workshop gives a time for. */
export const moduleOneTime: Fact = {
  value: 'About 15 to 20 minutes',
  source: {
    file: WORKSHOP_INTRODUCTION,
    quote: 'It takes about 15–20 minutes and sets the context for everything that follows',
  },
};

/**
 * Module 5, as the Workshop's guide lists it. The README's list of modules, which `workshopModules`
 * follows, ends with Module 4.
 */
export const moduleFive = {
  id: 'module-5',
  name: 'Module 5',
  title: 'Observe & evaluate with CloudWatch Omni',
  summary:
    "Put the platform's logs, traces and agent runs in one Amazon CloudWatch Omni space, then score agent quality with AgentCore Evaluations, on demand and continuously.",
  source: {
    file: WORKSHOP_GUIDE,
    heading: 'What will I build?',
    quote: "put the platform's logs, traces and agent runs in one Amazon CloudWatch Omni space",
  } satisfies Source,
  /** The module's own page, which carries its title and says that it is for every track. */
  page: [
    { file: WORKSHOP_MODULE_5, quote: 'title: "Module 5: Observe & evaluate with CloudWatch Omni"' },
    { file: WORKSHOP_MODULE_5, quote: '**All tracks** (Part A for Tracks 2 and 3, Part B for Tracks 1 and 3)' },
  ] satisfies Source[],
};

/**
 * Says where Module 5 comes from. The section on the modules, on the same page, follows the README
 * and has five of them, so the agenda says why it has one more.
 */
export const moduleFiveNote = {
  text: "Module 5 is in the Workshop's guide, which lists it for every track. The README's list of modules, which the section on the modules follows, ends with Module 4.",
  sources: [moduleFive.source, moduleFive.page[1], WHAT_YOULL_BUILD] satisfies Source[],
};

/** The heading above the steps. */
export const agendaTitle = 'The agenda';

/** The step this site adds after the last module. */
export const closingStep: AgendaItem = {
  id: 'close',
  name: 'To close',
  title: 'The self-check and a route',
  summary:
    'Each team ticks the production readiness self-check for its own platform and writes down the route it takes from here.',
  kind: 'close',
  links: [
    { label: 'Production readiness self-check', to: SELF_CHECK_PATH },
    { label: 'The three routes', to: `${PATHS.whichProject}#by-route` },
  ],
};

/** The day, step by step: the track's modules in the track's order, Module 5, and the last step. */
export function buildDayAgenda(): AgendaItem[] {
  const modules: AgendaItem[] = buildDayTrack().modules.map((name) => {
    const module = workshopModules.find((entry) => entry.name === name);
    if (!module) throw new Error(`the track names ${name}, which workshopModules does not have`);
    return {
      id: module.id,
      name: module.name,
      title: module.title,
      summary: module.summary,
      kind: 'module',
      time: module.id === 'module-1' ? moduleOneTime : undefined,
      source: module.source,
    };
  });
  return [
    ...modules,
    {
      id: moduleFive.id,
      name: moduleFive.name,
      title: moduleFive.title,
      summary: moduleFive.summary,
      kind: 'module',
      source: moduleFive.source,
    },
    closingStep,
  ];
}

/**
 * The two durations the Workshop's documents give for the track. The guide counts Module 5 and
 * the README does not, so the section shows both and says which is which.
 */
export const buildDayDurations = {
  guide: {
    value: 'About 3.5 to 4.5 hours',
    source: {
      file: WORKSHOP_GUIDE,
      heading: 'Choose your track',
      quote: 'Modules 1 → 2 → 3a → 3b → 4 → 5 end-to-end | ~3.5–4.5 hrs',
    },
  } satisfies Fact,
  readme: {
    /** Equal to the duration of the track in `workshopTracks`; a test holds that. */
    value: 'About 3 to 4 hours',
    source: {
      file: WORKSHOP_README_PATH,
      heading: 'Choose your track',
      quote: 'Modules 1 → 2 → 3a → 3b → 4 end-to-end | ~3–4 hrs',
    },
  } satisfies Fact,
  /** What to do with the two figures. This sentence is this site's. */
  advice: 'Plan the day around the longer figure, and add the breaks.',
};

/** The two figures as one sentence, each in front of its source. */
export const buildDayDurationParts = {
  lead: 'How long the modules take:',
  guide: `${buildDayDurations.guide.value.toLowerCase()} with Module 5, in the Workshop's guide`,
  readme: `${buildDayDurations.readme.value.toLowerCase()} without it, in its README`,
};

/**
 * For a team with less than a day. The section on the tracks, on the same page, has what the
 * README says of the two shorter ones, so no figure is repeated here.
 */
export const buildDayShorter = {
  text: 'With half a day, take one of the two shorter tracks of the Workshop.',
  link: { label: 'The three tracks', to: '#tracks' } satisfies AgendaLink,
};

/** One line of the list for whoever runs the day: a fact the site already sources, and what to do with it. */
export interface DayCheck {
  id: string;
  /** What to do, in a few words. */
  title: string;
  /** The Workshop's own statement behind it. */
  fact: Fact;
  /** More sources for a part of the line that `fact` does not carry. */
  also?: { text: string; source: Source };
  link?: AgendaLink;
}

export const dayChecksTitle = 'Before and after the day';

/** Says where the lines come from. */
export const dayChecksNote = "Each line is the Workshop's own statement, as the facts on this page have it.";

const workshop = facts.workshop;

/** The list for whoever runs the day, in the order of the day. */
export const dayChecks: DayCheck[] = [
  {
    id: 'account',
    title: 'One account for each team',
    fact: workshop.accountTopology,
    also: {
      text: 'At an AWS event the account is provided.',
      source: {
        file: WORKSHOP_GUIDE,
        heading: 'AWS account requirements and costs',
        quote: '**At an AWS Event:** An AWS account will be provided for you at no cost.',
      },
    },
  },
  {
    id: 'region',
    title: 'A Region the Workshop supports',
    fact: workshop.regions,
  },
  {
    id: 'deploy',
    title: 'Deploy before the day, not during it',
    fact: workshop.firstDeploy,
    link: { label: 'Workshop prerequisites', to: `${PATHS.prerequisites}#workshop` },
  },
  {
    id: 'cost',
    title: 'Know the cost of each account',
    fact: workshop.cost,
    link: { label: 'Costs and cleanup for the Workshop', to: `${PATHS.costsAndCleanup}#workshop` },
  },
  {
    id: 'teardown',
    title: 'Tear down before anyone leaves',
    fact: workshop.teardown,
    // On the Workshop page itself: its last section has the commands and what stays behind.
    link: { label: 'Teardown and what stays behind', to: '#teardown' },
  },
];
