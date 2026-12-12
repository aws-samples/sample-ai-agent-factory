/**
 * "Where it fits": the three lines under the header of a project page.
 *
 * Apart from one sentence of framing, nothing is written down here. Every line is read from data
 * the site already holds:
 *
 * - the routes a project serves, and the projects beside it on those routes, from `adoptionRoutes.ts`;
 * - the questions it has something to show for, from the three questions in `platformPicture.ts`
 *   and the project's column of the capability matrix.
 *
 * Pure data: no React, no imports from components or pages.
 */
import { capabilities, type ProjectId } from './data';
import {
  implementsCapability,
  listPhrase,
  routeNeighbours,
  routesServedBy,
  type RouteNeighbour,
  type RouteRole,
  type ServedRoute,
} from './adoptionRoutes';
import { capabilityMatrix, type Posture } from './matrix';
import { platformQuestions, type PlatformQuestion } from './platformPicture';

/** Says whose reading the lines are. Framing: it states nothing about a project and carries no number. */
export const whereItFitsNote =
  "The routes and the questions are this site's reading of the repository. Each link opens the page that shows what a line rests on.";

/** A capability a project implements, under a question it helps to answer. */
export interface AnsweringCapability {
  id: string;
  name: string;
  posture: Posture;
}

/** One of the three questions, with the capabilities a project has to show for it. */
export interface AnsweredQuestion {
  question: PlatformQuestion;
  capabilities: AnsweringCapability[];
}

/**
 * The questions a project has something to show for: a question counts when the project's cell in
 * the capability matrix implements at least one of the capabilities the question is about.
 */
export function questionsAnsweredBy(projectId: ProjectId): AnsweredQuestion[] {
  return platformQuestions.flatMap((question) => {
    const answering = question.capabilityIds.flatMap((capabilityId): AnsweringCapability[] => {
      const capability = capabilities.find((entry) => entry.id === capabilityId);
      const row = capabilityMatrix.find((entry) => entry.capabilityId === capabilityId);
      if (!capability || !row) throw new Error(`Question "${question.id}" names unknown capability "${capabilityId}"`);
      const cell = row.cells[projectId];
      return implementsCapability(cell) ? [{ id: capability.id, name: capability.name, posture: cell.posture }] : [];
    });
    return answering.length > 0 ? [{ question, capabilities: answering }] : [];
  });
}

/** The capabilities under one question that share a posture, in the order the question names them. */
export interface PostureGroup {
  posture: Posture;
  capabilities: AnsweringCapability[];
}

/** An answer's capabilities grouped by posture, in the order each posture first appears. */
export function byPosture(answer: AnsweredQuestion): PostureGroup[] {
  const groups: PostureGroup[] = [];
  for (const capability of answer.capabilities) {
    const group = groups.find((entry) => entry.posture === capability.posture);
    if (group) group.capabilities.push(capability);
    else groups.push({ posture: capability.posture, capabilities: [capability] });
  }
  return groups;
}

/** Another project, with its role on each route it shares with this one. */
export interface NeighbourProject {
  projectId: ProjectId;
  /** One entry per role, with the numbers of the routes on which the project has it. */
  roles: Array<{ role: RouteRole; routeNumbers: number[] }>;
}

/** The neighbours of a project grouped by project, in the order each one first appears on the routes. */
export function neighbourProjects(neighbours: RouteNeighbour[]): NeighbourProject[] {
  const grouped: NeighbourProject[] = [];
  for (const neighbour of neighbours) {
    let project = grouped.find((entry) => entry.projectId === neighbour.projectId);
    if (!project) {
      project = { projectId: neighbour.projectId, roles: [] };
      grouped.push(project);
    }
    const role = project.roles.find((entry) => entry.role === neighbour.role);
    if (role) role.routeNumbers.push(neighbour.route.number);
    else project.roles.push({ role: neighbour.role, routeNumbers: [neighbour.route.number] });
  }
  return grouped;
}

/** How a role reads in a sentence, before the routes on which a neighbour has it. */
const NEIGHBOUR_ROLE_PHRASES: Record<RouteRole, string> = {
  start: 'the starting point of',
  practice: 'hands-on practice for',
  beside: 'alongside on',
};

/** "the starting point of route 1; alongside on routes 2 and 3": what a neighbour is, and where. */
export function neighbourPhrase(neighbour: NeighbourProject): string {
  return neighbour.roles
    .map(({ role, routeNumbers }) => {
      const routes = `${routeNumbers.length === 1 ? 'route' : 'routes'} ${listPhrase(routeNumbers.map(String))}`;
      return `${NEIGHBOUR_ROLE_PHRASES[role]} ${routes}`;
    })
    .join('; ');
}

/** The three lines of one project. */
export interface WhereItFits {
  routes: ServedRoute[];
  answers: AnsweredQuestion[];
  neighbours: NeighbourProject[];
}

export function whereItFits(projectId: ProjectId): WhereItFits {
  return {
    routes: routesServedBy(projectId),
    answers: questionsAnsweredBy(projectId),
    neighbours: neighbourProjects(routeNeighbours(projectId)),
  };
}
