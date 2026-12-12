/**
 * "By situation": eight sentences a reader may recognise, and where each one starts.
 *
 * A situation is this site's guidance, like "By role" and "By time available" in `tracks.ts`. Its
 * sentence is framing: it states nothing about a project and carries no number. Everything it
 * answers with is taken from data the site already holds and checks:
 *
 * - the project and the page to open come from a site path in `tracks.ts`;
 * - the route comes from `adoptionRoutes.ts`, and has to be a route that names that project;
 * - the first step and the step after it are pages of this site;
 * - "good to know" is one fact of the project from `facts.ts`, shown with its source.
 *
 * `situations.test.ts` holds these invariants.
 *
 * Pure data: no React, no imports from components or pages.
 */
import type { ProjectId } from './data';
import { FACT_LABELS, facts, type Fact, type ProjectFacts } from './facts';
import { adoptionRoutes, type AdoptionRoute, type RouteId } from './adoptionRoutes';
import { getSitePath, type SitePath, type SitePathId } from './tracks';

/** The two groups, in display order. */
export type SituationGroupId = 'goal' | 'today';

export const situationGroups: ReadonlyArray<{ id: SituationGroupId; title: string }> = [
  { id: 'goal', title: 'What you want to do' },
  { id: 'today', title: 'Where you stand today' },
];

/** A step: what to do, and the page of this site that does it (a route, with or without a fragment). */
export interface SituationStep {
  text: string;
  to: string;
}

/** One situation and what it answers with. */
export interface Situation {
  /** Stable id, used as the fragment id of the entry. */
  id: string;
  group: SituationGroupId;
  /** The reader's sentence. Framing. */
  sentence: string;
  /** The site path that answers it. Its first project is the project to open. */
  pathId: SitePathId;
  /** The route it belongs to; more than one where the project is on several and the situation does not choose. */
  routeIds: RouteId[];
  firstStep: SituationStep;
  then: SituationStep;
  /** The fact of the project that is good to know before starting. */
  goodToKnow: keyof ProjectFacts;
}

export const situationsLead =
  'Pick the sentence that fits. Each one answers with a project to open, the route it belongs to, a first step and the step after it.';

export const situations: Situation[] = [
  {
    id: 'pilots-without-a-platform',
    group: 'goal',
    sentence: 'Several pilots run, and each one built its own controls.',
    pathId: 'evaluate-blueprint',
    routeIds: ['managed-platform'],
    firstStep: { text: 'Read what the Blueprint validated, and where.', to: '/reference/support-envelope/#envelope-blueprint' },
    then: { text: 'Follow one agent from a pull request to production.', to: '/concepts/agent-factory/#ships' },
    goodToKnow: 'accountTopology',
  },
  {
    id: 'coding-assistants',
    group: 'goal',
    sentence: 'Developers use coding assistants, and the tools those reach need control.',
    pathId: 'govern-tools',
    routeIds: ['own-stack', 'managed-runtime', 'managed-platform'],
    firstStep: { text: 'Deploy the gateway from its quickstart.', to: '/projects/mcp-gateway/#quickstart' },
    then: { text: 'Connect a coding assistant and watch a call be allowed, refused and redacted.', to: '/projects/mcp-gateway/#see-it-work' },
    goodToKnow: 'firstDeploy',
  },
  {
    id: 'agents-for-day-to-day-work',
    group: 'goal',
    sentence: 'Teams outside engineering want agents for their day-to-day work.',
    pathId: 'build-visually',
    routeIds: ['managed-runtime'],
    firstStep: { text: 'Deploy the platform from its quickstart.', to: '/projects/self-service/#quickstart' },
    then: { text: 'Start a first agent from a template.', to: '/projects/self-service/#templates' },
    goodToKnow: 'firstDeploy',
  },
  {
    id: 'a-process-around-agents',
    group: 'goal',
    sentence: 'A whole process is being redesigned around agents.',
    pathId: 'evaluate-blueprint',
    routeIds: ['managed-platform'],
    firstStep: { text: 'See what a team starts from on a golden path.', to: '/projects/blueprint/#golden-paths' },
    then: { text: 'Compare who runs each capability on the three routes.', to: '/concepts/capability-contracts/#routes' },
    goodToKnow: 'regions',
  },
  {
    id: 'agents-on-our-own-stack',
    group: 'today',
    sentence: 'Our agents already run on a stack we chose.',
    pathId: 'govern-tools',
    routeIds: ['own-stack'],
    firstStep: { text: 'Deploy the gateway from its quickstart.', to: '/projects/mcp-gateway/#quickstart' },
    then: { text: 'Read the contract of every capability you keep.', to: '/concepts/capability-contracts/#routes' },
    goodToKnow: 'status',
  },
  {
    id: 'own-gateway-managed-runtime',
    group: 'today',
    sentence: 'We run a model gateway and want a managed runtime under new agents.',
    pathId: 'learn-platform',
    routeIds: ['managed-runtime'],
    firstStep: { text: 'Pick a track that ends with a deployed agent.', to: '/projects/workshop/#tracks' },
    then: { text: 'Find the modules that build the gateway and the agent.', to: '/projects/workshop/#modules' },
    goodToKnow: 'handsOnTime',
  },
  {
    id: 'security-wants-proof',
    group: 'today',
    sentence: 'Security wants to see a control work before anything ships.',
    pathId: 'govern-tools',
    routeIds: ['own-stack'],
    firstStep: { text: 'Watch the gateway allow, refuse and redact a call.', to: '/projects/mcp-gateway/#see-it-work' },
    then: { text: 'Compare the security controls of the four projects.', to: '/reference/security/' },
    goodToKnow: 'authAndPolicy',
  },
  {
    id: 'new-and-learning',
    group: 'today',
    sentence: 'We are new to this and want to learn by building.',
    pathId: 'learn-platform',
    routeIds: ['own-stack', 'managed-runtime', 'managed-platform'],
    firstStep: { text: 'Open the Workshop and choose a track.', to: '/projects/workshop/#tracks' },
    then: { text: 'Compare the four projects before you choose one.', to: '/start/which-project/#compare' },
    goodToKnow: 'cost',
  },
];

/** A situation with everything it answers with resolved. */
export interface ResolvedSituation extends Situation {
  path: SitePath;
  projectId: ProjectId;
  routes: AdoptionRoute[];
  fact: Fact;
  factLabel: string;
}

/** Resolve the path, the project, the routes and the fact of a situation. */
export function resolveSituation(situation: Situation): ResolvedSituation {
  const path = getSitePath(situation.pathId);
  if (!path) throw new Error(`Situation "${situation.id}" names unknown path "${situation.pathId}"`);
  const projectId = path.projects[0];
  return {
    ...situation,
    path,
    projectId,
    routes: adoptionRoutes.filter((route) => situation.routeIds.includes(route.id)),
    fact: facts[projectId][situation.goodToKnow],
    factLabel: FACT_LABELS[situation.goodToKnow],
  };
}

/** The situations of one group, resolved, in the order written above. */
export function situationsIn(group: SituationGroupId): ResolvedSituation[] {
  return situations.filter((situation) => situation.group === group).map(resolveSituation);
}
