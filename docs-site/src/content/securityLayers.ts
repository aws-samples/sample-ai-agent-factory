/**
 * The security controls read by line of defence.
 *
 * The security matrix compares the projects control by control. This module reads the same cells in
 * the order a call meets them: who is calling, what the caller may do, what passes, where traffic
 * and data stay, and what is on record afterwards. Nothing about a project is written here: a
 * control is a cell of `securityMatrix`, with its posture, its text and its sources, and what stays
 * with the reader is a limitation of `limitations.ts`, shown by its own title and linked to its
 * verbatim text on the support envelope page.
 *
 * The five layers and the order are this site's reading. Which limitation belongs to which layer is
 * a reading too; the tests hold that every row of the matrix is in exactly one layer and that no
 * limitation is listed twice.
 */
import { projects, type ProjectId } from './data';
import { limitations, type Limitation } from './limitations';
import { securityMatrix, type MatrixCell, type Posture, type SecurityControlId } from './matrix';

export type DefenceLayerId = 'identity' | 'access' | 'content' | 'network-data' | 'evidence';

/** One line of defence. */
export interface DefenceLayer {
  id: DefenceLayerId;
  name: string;
  /** What the layer settles, as the question a reviewer asks. */
  question: string;
  /** The rows of the security matrix that belong to the layer. */
  controlIds: SecurityControlId[];
  /** Ids of the limitations in `limitations.ts` that leave work in this layer with the reader. */
  limitationIds: string[];
}

/** Says what the view is, and which part of it is the site's reading. */
export const securityLayersLead =
  "The same cells in the order a call meets them: who is calling, what the caller may do, what passes, where traffic and data stay, and what is on record afterwards. The grouping is this site's reading. Every control and every limitation under it is the project's own, with its source.";

/** Shown in a layer that names no limitation. */
export const noLimitationNote =
  "No limitation in the projects' documents is listed for this layer. That does not say there is none: read each control's text and source.";

export const securityLayers: DefenceLayer[] = [
  {
    id: 'identity',
    name: 'Identity',
    question: 'Who is calling?',
    controlIds: ['authn'],
    limitationIds: ['gateway-access-vs-id-token', 'gateway-pre-token-lambda'],
  },
  {
    id: 'access',
    name: 'Access',
    question: 'What may the caller do?',
    controlIds: ['authz'],
    limitationIds: [
      'self-service-rbac-advisory',
      'gateway-iam-scope',
      'gateway-config-profiles',
      'blueprint-rate-limiting',
      'blueprint-cedar-wrapper',
    ],
  },
  {
    id: 'content',
    name: 'Content',
    question: 'What goes in, and what comes back?',
    controlIds: ['guardrails'],
    limitationIds: [],
  },
  {
    id: 'network-data',
    name: 'Network and data',
    question: 'Where can traffic go, and how is data kept?',
    controlIds: ['network', 'encryption'],
    limitationIds: [
      'workshop-vpc-block-public-access',
      'self-service-waf-scope',
      'self-service-no-vpc-egress',
      'blueprint-vpc-lattice',
      'blueprint-runtime-network-mode',
    ],
  },
  {
    id: 'evidence',
    name: 'Evidence',
    question: 'What is on record afterwards?',
    controlIds: ['audit'],
    limitationIds: ['gateway-log-retention', 'blueprint-transaction-search'],
  },
];

/** One cell of the security matrix, placed in a layer. */
export interface LayerControl {
  controlId: SecurityControlId;
  controlName: string;
  projectId: ProjectId;
  cell: MatrixCell;
}

/** One limitation that leaves work in a layer with the reader. */
export interface LayerLimitation {
  projectId: ProjectId;
  limitation: Limitation;
  /** What the list shows: the limitation's title, or its text when it has none. */
  label: string;
  /**
   * For a limitation without a title: the heading of the document it stands under, which says what
   * the bare text is an item of ("Outside the current envelope").
   */
  context?: string;
}

export interface ResolvedLayer extends DefenceLayer {
  /** 1 for the first layer a call meets. */
  number: number;
  /** Cells whose project has the control, at any posture. */
  controls: LayerControl[];
  /** Cells whose project says it does not have the control. */
  notCovered: LayerControl[];
  limitations: LayerLimitation[];
}

/** True when the cell says the project has the control, whatever its posture. */
export function hasControl(cell: MatrixCell): boolean {
  return cell.posture !== 'not-applicable' && cell.posture !== 'outside-envelope';
}

function findLimitation(id: string): LayerLimitation {
  for (const project of projects) {
    const limitation = limitations[project.id].find((entry) => entry.id === id);
    if (limitation) {
      return {
        projectId: project.id,
        limitation,
        label: limitation.title ?? limitation.text,
        context: limitation.title ? undefined : limitation.source.heading,
      };
    }
  }
  throw new Error(`No limitation with id "${id}"`);
}

function cellsOf(controlId: SecurityControlId): LayerControl[] {
  const row = securityMatrix.find((entry) => entry.id === controlId);
  if (!row) throw new Error(`No security matrix row for "${controlId}"`);
  return projects.map((project) => ({
    controlId,
    controlName: row.name,
    projectId: project.id,
    cell: row.cells[project.id],
  }));
}

/** Every layer with its cells and its limitations, in the order a call meets them. */
export function resolveLayers(): ResolvedLayer[] {
  return securityLayers.map((layer, index) => {
    const cells = layer.controlIds.flatMap(cellsOf);
    return {
      ...layer,
      number: index + 1,
      controls: cells.filter((entry) => hasControl(entry.cell)),
      notCovered: cells.filter((entry) => !hasControl(entry.cell)),
      limitations: layer.limitationIds.map(findLimitation),
    };
  });
}

/** The counts above the layers. Every number is counted from the matrix and the lists above. */
export interface LayerTally {
  /** Cells whose project has the control. */
  controls: number;
  /** The same cells by posture, most binding first, without the postures that have none. */
  byPosture: Array<{ posture: Posture; count: number }>;
  /** Cells whose project says it does not have the control. */
  notCovered: number;
  /** Limitations named under the layers. */
  limitations: number;
}

const TALLY_ORDER: Posture[] = ['enforced', 'advisory', 'illustrative'];

export function layerTally(layers: ResolvedLayer[] = resolveLayers()): LayerTally {
  const controls = layers.flatMap((layer) => layer.controls);
  return {
    controls: controls.length,
    byPosture: TALLY_ORDER.map((posture) => ({
      posture,
      count: controls.filter((entry) => entry.cell.posture === posture).length,
    })).filter((entry) => entry.count > 0),
    notCovered: layers.reduce((sum, layer) => sum + layer.notCovered.length, 0),
    limitations: layers.reduce((sum, layer) => sum + layer.limitations.length, 0),
  };
}
