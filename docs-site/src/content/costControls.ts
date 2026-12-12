/**
 * Two additions to the Costs and cleanup page: where cost sits, and what the projects have for it.
 *
 * Where cost sits. The Blueprint's README splits its cost model into two layers, the shared
 * Platform and the Workstream. The names of the layers and their items are the README's own, in
 * its order: `costControls.test.ts` reads the two lines of the README and compares. The lists say
 * where cost sits and not what it comes to, because the Blueprint documents no figure.
 *
 * Cost controls. Nothing about a project is written here. A control is the project's cell in the
 * Cost row of the capability matrix, with its posture, its text and its sources. Two notes follow:
 * the billed cost view of the Blueprint's optional portal, whose text rests on the guide's own
 * lines and whose limit is a limitation of `limitations.ts`, and teardown, which is read from the
 * teardown fact of every project.
 */
import { projects, type ProjectId } from './data';
import { facts, type Source } from './facts';
import { limitations, type Limitation } from './limitations';
import { capabilityMatrix, type MatrixCell } from './matrix';
import { PORTAL_GUIDE } from './projects/blueprint-portal';

const BLUEPRINT_README = 'enterprise-agentic-ai-platform-blueprint/README.md';
const COST_SECTION = '8. Cost';

/* ------------------------------------------------------------------ where cost sits */

/** One of the two layers of the Blueprint's cost model. */
export interface CostLayer {
  id: 'shared' | 'workstream';
  /** The README's name of the layer. */
  name: string;
  /** Who the layer is carried for, in this site's words. */
  carriedFor: string;
  /** The README's items, in its order, each with its first letter in upper case. */
  items: string[];
  /** The line of the README that lists them. */
  source: Source;
}

export const costLayersTitle = 'Where cost sits: the shared Platform, and each application';

/** Says what the two lists are and what they are not. */
export const costLayersLead =
  "The Blueprint's README splits its cost model into two layers. The first is shared by every application on the platform. The second is added with each application. Both lists are the README's own. They say where cost sits and not what it comes to: the Blueprint documents no figure.";

export const costLayers: CostLayer[] = [
  {
    id: 'shared',
    name: 'Shared Platform cost',
    carriedFor: 'Shared by every application on the platform',
    items: [
      'Inference Gateways',
      'Pipelines',
      'Registry governance',
      'Security services',
      'Central observability',
      'Platform operations',
    ],
    source: {
      file: BLUEPRINT_README,
      heading: COST_SECTION,
      quote:
        'Inference Gateways, pipelines, Registry governance, security services, central observability, and platform operations.',
    },
  },
  {
    id: 'workstream',
    name: 'Workstream cost',
    carriedFor: 'Attributable to one application or portfolio',
    items: [
      'Runtime',
      'Memory',
      'Tool Gateway',
      'Tools',
      'Data',
      'Logs',
      'Builds',
      'Model consumption attributable to an application or portfolio',
    ],
    source: {
      file: BLUEPRINT_README,
      heading: COST_SECTION,
      quote: 'Runtime, Memory, Tool Gateway, tools, data, logs, builds, and model consumption attributable to an application',
    },
  },
];

/** What the amounts depend on, as the README lists it. */
export const costDrivers: { text: string; source: Source } = {
  text: 'What either layer comes to depends on model traffic, Runtime duration, retention, VPC endpoints, build frequency, security services, and optional account-wide observability.',
  source: {
    file: BLUEPRINT_README,
    heading: COST_SECTION,
    quote: 'Costs depend on model traffic, Runtime duration, retention, VPC endpoints, build frequency, security services,',
  },
};

/* ------------------------------------------------------------------ cost controls */

export const costControlsTitle = 'Cost controls in the repository';

export const costControlsLead =
  'What each project has for cost, as the Cost row of the capability matrix states it, with the posture and the file that says so. Postures are coarse on purpose: read the text before relying on a control.';

/** The id of the row of the capability matrix the controls are read from. */
export const COST_CAPABILITY_ID = 'cost';

/** One project's cell in the Cost row. */
export interface CostControl {
  projectId: ProjectId;
  cell: MatrixCell;
}

/** The Cost row of the capability matrix, one entry for each project, in the order of `projects`. */
export function costControls(): CostControl[] {
  const row = capabilityMatrix.find((entry) => entry.capabilityId === COST_CAPABILITY_ID);
  if (!row) throw new Error(`The capability matrix has no "${COST_CAPABILITY_ID}" row`);
  return projects.map((project) => ({ projectId: project.id, cell: row.cells[project.id] }));
}

/** The billed cost view of the Blueprint's optional portal. */
export interface BilledCostNote {
  title: string;
  text: string;
  /** What has to be switched on for it. */
  condition: string;
  sources: Source[];
  /** The id of the limitation in `limitations.ts` that says what of it is not validated. */
  limitationId: string;
}

export const billedCostNote: BilledCostNote = {
  title: 'Billed cost in one view',
  text: "The Blueprint's optional portal shows the month's cost by agent, by tenant, by application and by cost centre: what carries a value of the tag, what carries none, and the share that is allocated. A figure that is not known is said to be not known. It is never shown as zero.",
  condition: 'Blueprint, with the optional portal and its billed cost opt-in',
  sources: [
    {
      file: PORTAL_GUIDE,
      heading: 'Billed cost',
      quote: 'what carries a value of the tag, what carries none, and the share that is allocated',
    },
    {
      file: PORTAL_GUIDE,
      heading: 'Billed cost',
      quote: 'A figure that is not known is said to be not known. It is never shown as zero.',
    },
  ],
  limitationId: 'blueprint-portal-billed-cost',
};

/** The limitation that bounds the billed cost view, from `limitations.ts`. */
export function billedCostLimitation(): Limitation {
  const limitation = limitations.blueprint.find((entry) => entry.id === billedCostNote.limitationId);
  if (!limitation) throw new Error(`No limitation with id "${billedCostNote.limitationId}"`);
  return limitation;
}

export const teardownNoteTitle = 'Teardown that is written down';

/** The projects whose teardown fact is documented, in the order of `projects`. */
export function teardownDocumented(): ProjectId[] {
  return projects
    .filter((project) => {
      const fact = facts[project.id].teardown;
      return !fact.notDocumented && fact.source !== undefined;
    })
    .map((project) => project.id);
}
