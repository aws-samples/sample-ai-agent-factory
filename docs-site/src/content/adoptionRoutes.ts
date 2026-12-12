/**
 * Three routes to the same capability contracts.
 *
 * A route says where a reader starts from: agents on a stack of their own, a managed runtime with
 * a gateway they already operate, or every capability on managed services. Two kinds of text live
 * here, and they follow the rules of `platformPicture.ts`.
 *
 * - Framing: the three routes, their names and the sentence on when each fits. This is the site's
 *   own reading of the choices the READMEs describe. It states nothing about a project and carries
 *   no number.
 * - Statements about a project: why a project is the starting point of a route, where the Workshop
 *   lets a reader try it, what stands beside it and what the step after it is. Each carries
 *   `sources` whose `quote` is a verbatim substring of the cited repository file. `facts.test.ts`
 *   reads this module like every other content module.
 *
 * Who runs a capability on a route is not written down here. It is read from the capability
 * matrix: a route has one starting project, and a capability is "in the sample" when that
 * project's cell in the matrix implements it, and "yours" when it does not. So a change to the
 * matrix changes the routes, and no cell can be typed by hand. `adoptionRoutes.test.ts` holds the
 * invariants.
 *
 * Pure data: no React, no imports from components or pages.
 */
import { capabilities, type ProjectId } from './data';
import type { Source } from './facts';
import { capabilityMatrix, type MatrixCell } from './matrix';

const ROOT_README = 'README.md';
const WORKSHOP_README = 'workshop-building-agentic-ai-platform/README.md';
const WORKSHOP_MODULE_4_ARCHITECTURE = 'workshop-building-agentic-ai-platform/content/module-4/architecture/index.en.md';
const WORKSHOP_MODULE_4_LLM_GATEWAY =
  'workshop-building-agentic-ai-platform/content/module-4/connect-llm-gateway/index.en.md';
const SELF_SERVICE_README = 'Agentic-ai-self-service/README.md';
const GATEWAY_README = 'enterprise-mcp-governance-gateway/README.md';
const BLUEPRINT_README = 'enterprise-agentic-ai-platform-blueprint/README.md';

/** Stable ids of the three routes. Used in fragment ids and as radio values. */
export type RouteId = 'own-stack' | 'managed-runtime' | 'managed-platform';

/** What a project is on a route. */
export type RouteRole = 'start' | 'practice' | 'beside';

/** How each role reads beside a project name. */
export const ROUTE_ROLE_LABELS: Record<RouteRole, string> = {
  start: 'starting point',
  practice: 'hands-on',
  beside: 'alongside',
};

/** A project on a route: one sentence of this site, and the repository lines behind it. */
export interface RouteProject {
  projectId: ProjectId;
  text: string;
  sources: Source[];
}

/** One route. */
export interface AdoptionRoute {
  id: RouteId;
  /** Position in the order the site shows the routes: from the least the samples run to the most. */
  number: 1 | 2 | 3;
  /** Full name, as a heading. */
  name: string;
  /** Short name, for a button or a table column. */
  shortName: string;
  /** When the route fits, in the reader's words. Framing. */
  fits: string;
  /** The project to start with. The route reads this project's column of the capability matrix. */
  start: RouteProject;
  /** Where the route can be tried hands-on, with the Workshop modules that do it. */
  practice: RouteProject & { modules: string[] };
  /** Projects that stand beside the starting project on this route. */
  beside: RouteProject[];
  /** One step further from this route, and the project that shows it. */
  next: RouteProject;
}

/** Who runs a capability on a route. */
export type RouteOwner = 'sample' | 'reader';

/** The visible label of each owner. */
export const ROUTE_OWNER_LABELS: Record<RouteOwner, string> = {
  sample: 'In the sample',
  reader: 'You run it',
};

/** One capability on one route, read from the capability matrix. */
export interface RouteCell {
  capabilityId: string;
  capabilityName: string;
  owner: RouteOwner;
  /** The route's starting project. */
  projectId: ProjectId;
  /** That project's cell in the capability matrix: posture, text and source. */
  cell: MatrixCell;
  /** For a capability that stays with the reader: what any implementation has to preserve. */
  contract?: string;
}

const MCP_CLIENT_SOURCE: Source = {
  file: GATEWAY_README,
  quote: 'behind one MCP URL that an MCP client (e.g. Kiro) connects to.',
};

/** The MCP Gateway beside a platform: the same sentence and source on both routes that have one. */
const GATEWAY_BESIDE: RouteProject = {
  projectId: 'mcp-gateway',
  text: 'For an MCP client outside the platform, such as a coding assistant, the MCP Gateway is a governed endpoint of its own.',
  sources: [
    MCP_CLIENT_SOURCE,
    {
      file: GATEWAY_README,
      heading: 'Hands-on governance walkthrough (the real test)',
      quote: 'drive the governed tools through a **real coding',
    },
  ],
};

export const adoptionRoutes: AdoptionRoute[] = [
  {
    id: 'own-stack',
    number: 1,
    name: 'Keep the stack you have',
    shortName: 'Your own stack',
    fits: 'Your agents already run on a stack you chose, with your framework, your runtime and your model access, and they stay there.',
    start: {
      projectId: 'mcp-gateway',
      text: 'The MCP Gateway puts authentication, policy and an audit record in front of your tools, behind one address that an MCP client connects to. It brings no agent runtime.',
      sources: [
        MCP_CLIENT_SOURCE,
        {
          file: GATEWAY_README,
          heading: '3. See the audit trail',
          quote: 'one structured `request_audit` record per call (user, tool, args keys)',
        },
      ],
    },
    practice: {
      projectId: 'workshop',
      modules: ['Module 2', 'Module 3a'],
      text: 'Modules 2 and 3a build a model gateway and a tool catalogue from open-source parts that run in your own account.',
      sources: [
        {
          file: WORKSHOP_README,
          quote: 'proven open-source components (LiteLLM, MCP Gateway & Registry, Strands Agents, and FAST)',
        },
        { file: WORKSHOP_MODULE_4_ARCHITECTURE, heading: 'Verify platform foundations', quote: 'tools are registered in a self-managed catalog' },
      ],
    },
    beside: [],
    next: {
      projectId: 'workshop',
      text: 'Move one agent to a managed runtime and keep the gateways you run. Module 4 of the Workshop does this with the model gateway of Module 2.',
      sources: [
        {
          file: WORKSHOP_MODULE_4_LLM_GATEWAY,
          quote: 'point it at the LLM Gateway from Module 2 so all model invocations flow through the governed proxy',
        },
      ],
    },
  },
  {
    id: 'managed-runtime',
    number: 2,
    name: 'Managed runtime, your own gateway',
    shortName: 'Managed runtime, your gateway',
    fits: 'New agents should get a managed runtime, and a gateway you already operate stays in front of your models or your tools.',
    start: {
      projectId: 'self-service',
      text: 'Self-Service deploys an agent on AgentCore Runtime or as an AgentCore Harness. A LiteLLM proxy you already run can take the place of the tool gateway or become the agent catalogue. Both are opt-in.',
      sources: [
        {
          file: SELF_SERVICE_README,
          heading: 'Key Features',
          quote: 'Build agents on the canvas (code-generated AgentCore **Runtime**)',
        },
        {
          file: SELF_SERVICE_README,
          heading: 'Bring your own LiteLLM',
          quote: 'If you already run a **LiteLLM proxy**, it can serve two roles here: as an **MCP',
        },
        {
          file: SELF_SERVICE_README,
          heading: 'Key Features',
          quote: 'the AgentCore Gateway and the built-in registry remain the defaults',
        },
      ],
    },
    practice: {
      projectId: 'workshop',
      modules: ['Module 2', 'Module 4'],
      text: 'Module 4 deploys an agent on AgentCore Runtime and points it at the model gateway of Module 2.',
      sources: [
        {
          file: WORKSHOP_MODULE_4_LLM_GATEWAY,
          quote: 'point it at the LLM Gateway from Module 2 so all model invocations flow through the governed proxy',
        },
      ],
    },
    beside: [GATEWAY_BESIDE],
    next: {
      projectId: 'blueprint',
      text: 'Move model access behind a managed gateway. The Blueprint made that move itself.',
      sources: [
        {
          file: BLUEPRINT_README,
          // The quotes sit one level down; that subsection's heading has a dash this site does not use.
          heading: '3. Deviations and key design decisions',
          quote: 'The earlier repository path used a self-managed LiteLLM gateway.',
        },
        {
          file: BLUEPRINT_README,
          heading: '3. Deviations and key design decisions',
          quote: 'The current live-validated AWS reference uses AgentCore Gateway inference targets',
        },
      ],
    },
  },
  {
    id: 'managed-platform',
    number: 3,
    name: 'The whole platform on managed services',
    shortName: 'Whole platform, managed services',
    fits: 'Many teams will ship agents, and the shared layer should exist once, across accounts.',
    start: {
      projectId: 'blueprint',
      text: 'The Blueprint implements every capability of the matrix with AgentCore and other AWS services, as a multi-account reference.',
      sources: [
        {
          file: BLUEPRINT_README,
          heading: 'Capability contracts and replaceable implementations',
          quote: 'The repository supplies one integrated implementation so that the contracts can be deployed',
        },
      ],
    },
    practice: {
      projectId: 'workshop',
      modules: ['Module 3b', 'Module 4'],
      text: 'Module 3b builds the registry and the tool gateway on managed services, and Module 4 can connect its agent to them.',
      sources: [
        {
          file: WORKSHOP_MODULE_4_ARCHITECTURE,
          heading: 'Verify platform foundations',
          quote: 'fully managed, no infrastructure to maintain',
        },
      ],
    },
    beside: [GATEWAY_BESIDE],
    next: {
      projectId: 'blueprint',
      text: 'Add the next workstream. Each one begins from the same baseline and is connected to the same contracts.',
      sources: [
        {
          file: BLUEPRINT_README,
          heading: '1. Overview',
          quote: 'It is created from the same baseline and connected to the same platform contracts',
        },
      ],
    },
  },
];

/* ------------------------------------------------------------------ framing around the routes */

/** Lead of the section on the capability contracts page. */
export const routesLead =
  'One platform does not have to mean one product. The contracts stay the same on every route. What changes is who runs each capability, and what you add next. You can start on one route and move a part at a time.';

/** Lead of the section on "Which project fits?". */
export const routesChooserLead =
  'A platform does not have to sit on managed services from the first day. Pick the route that matches what you run today. Each one names the project to start with.';

/** Says whose reading the routes are, and what a part on the reader's own stack means for the tested envelope. */
export const routesNote =
  "The three routes are this site's reading of the choices the READMEs describe, not a structure the READMEs use. The projects are independent of each other. A capability you run yourself is outside what the samples tested, and its contract is yours to hold.";

/** The repository lines behind `routesNote` and behind the sentence that the contracts stay the same. */
export const routesNoteSources: Source[] = [
  {
    file: ROOT_README,
    heading: 'What This Is',
    quote: 'Each project is self-contained with its own deployment instructions and can be adopted independently.',
  },
  {
    file: ROOT_README,
    heading: 'Capability Architecture',
    quote: 'defines the outcomes and controls that any chosen implementation must preserve, regardless of product',
  },
  {
    file: ROOT_README,
    heading: 'Capability Architecture',
    quote: 'The support envelope applies only to the exact tested implementation.',
  },
  {
    file: BLUEPRINT_README,
    heading: '11. Choice architecture',
    quote: 'The reference defaults below are integrated choices, not universal mandates.',
  },
];

/** Heading and lead of the ladder under the route matrix. */
export const routesLadder = {
  title: 'From each route, one step further',
  lead: 'No route is final. Each has a next step that one of the samples shows.',
} as const;

/* ------------------------------------------------------------------ read from the capability matrix */

/** True when a matrix cell says that the project implements the capability. */
export function implementsCapability(cell: MatrixCell): boolean {
  return cell.posture !== 'not-applicable' && cell.posture !== 'outside-envelope';
}

function matrixRow(capabilityId: string) {
  const row = capabilityMatrix.find((entry) => entry.capabilityId === capabilityId);
  if (!row) throw new Error(`No capability matrix row for "${capabilityId}"`);
  return row;
}

/** Look up a route by id. */
export function getRoute(id: RouteId): AdoptionRoute {
  const route = adoptionRoutes.find((entry) => entry.id === id);
  if (!route) throw new Error(`Unknown route "${id}"`);
  return route;
}

/** One capability on one route. */
export function routeCell(route: AdoptionRoute, capabilityId: string): RouteCell {
  const capability = capabilities.find((entry) => entry.id === capabilityId);
  if (!capability) throw new Error(`Unknown capability "${capabilityId}"`);
  const projectId = route.start.projectId;
  const cell = matrixRow(capabilityId).cells[projectId];
  const owner: RouteOwner = implementsCapability(cell) ? 'sample' : 'reader';
  return {
    capabilityId,
    capabilityName: capability.name,
    owner,
    projectId,
    cell,
    contract: owner === 'reader' ? capability.contractNote : undefined,
  };
}

/** Every capability on one route, in the order of `capabilities`. */
export function routeCells(route: AdoptionRoute): RouteCell[] {
  return capabilities.map((capability) => routeCell(route, capability.id));
}

/** The role of a project on a route, or undefined when the route does not name it. */
export function roleOnRoute(route: AdoptionRoute, projectId: ProjectId): RouteRole | undefined {
  if (route.start.projectId === projectId) return 'start';
  if (route.practice.projectId === projectId) return 'practice';
  if (route.beside.some((entry) => entry.projectId === projectId)) return 'beside';
  return undefined;
}

/** "a", "a and b", "a, b and c": a list the way a sentence writes it. */
export function listPhrase(items: string[]): string {
  if (items.length <= 1) return items[0] ?? '';
  return `${items.slice(0, -1).join(', ')} and ${items[items.length - 1]}`;
}

/** "Modules 2 and 3a" from ['Module 2', 'Module 3a'], as a sentence names them. */
export function modulesPhrase(modules: string[]): string {
  const numbers = modules.map((module) => module.replace('Module ', ''));
  return `${numbers.length === 1 ? 'Module' : 'Modules'} ${listPhrase(numbers)}`;
}

/** A route that names a project, with the project's role on it. */
export interface ServedRoute {
  route: AdoptionRoute;
  role: RouteRole;
}

/** The routes that name a project, in route order. */
export function routesServedBy(projectId: ProjectId): ServedRoute[] {
  return adoptionRoutes.flatMap((route) => {
    const role = roleOnRoute(route, projectId);
    return role ? [{ route, role }] : [];
  });
}

/** Another project on a route this project serves. */
export interface RouteNeighbour {
  route: AdoptionRoute;
  projectId: ProjectId;
  role: RouteRole;
}

/** The other projects on the routes a project serves, in route order and then in the order start, practice, beside. */
export function routeNeighbours(projectId: ProjectId): RouteNeighbour[] {
  return routesServedBy(projectId).flatMap(({ route }) => {
    const onRoute: Array<{ projectId: ProjectId; role: RouteRole }> = [
      { projectId: route.start.projectId, role: 'start' },
      { projectId: route.practice.projectId, role: 'practice' },
      ...route.beside.map((entry): { projectId: ProjectId; role: RouteRole } => ({ projectId: entry.projectId, role: 'beside' })),
    ];
    return onRoute.filter((entry) => entry.projectId !== projectId).map((entry) => ({ route, ...entry }));
  });
}
