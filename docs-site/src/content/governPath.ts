/**
 * How an agent is governed and observed: one path from registration to containment.
 *
 * The concept page tells how an agent ships. This module tells what happens around it, as eight
 * steps, and names for each step the projects where it can be seen. The steps and their sentences
 * are this site's reading. Which project shows a step is not written here: it is read from a row of
 * the capability matrix, from a row of the security matrix, or from a control that the concept page
 * already lists with its source.
 */
import { capabilities, projects, type ProjectId } from './data';
import type { Source } from './facts';
import { capabilityMatrix, securityMatrix, type MatrixCell, type Posture, type SecurityControlId } from './matrix';
import { platformQuestions, type PlatformQuestion } from './platformPicture';

/** What in the repository shows a step. */
export type GovernEvidence =
  /** A row of the capability matrix: the projects whose cell has the capability, or the named ones of them. */
  | { kind: 'capability'; capabilityId: string; projectIds?: ProjectId[] }
  /** A row of the security matrix: the projects whose cell has the control. */
  | { kind: 'security'; controlId: SecurityControlId }
  /** A control listed under a question of the concept page, by its position there. */
  | { kind: 'control'; questionId: PlatformQuestion['id']; index: number };

export interface GovernStep {
  id: string;
  /** One verb. */
  title: string;
  /** What happens at the step, in one sentence that names no project. */
  text: string;
  evidence: GovernEvidence[];
}

export const governPathLead =
  "Eight steps around an agent, from the day it is registered to the day it has to be stopped, and the projects in this repository where each step can be seen. The steps are this site's reading. Which project shows a step is read from the capability matrix, from the security controls, or from a control listed above.";

export const governPath: GovernStep[] = [
  {
    id: 'register',
    title: 'Register',
    text: 'An agent or a tool is entered in a registry before anyone else can find it.',
    evidence: [{ kind: 'capability', capabilityId: 'registry' }],
  },
  {
    id: 'approve',
    title: 'Approve',
    text: 'A record waits for an approval before it is used.',
    evidence: [
      { kind: 'capability', capabilityId: 'registry', projectIds: ['workshop', 'self-service'] },
      { kind: 'control', questionId: 'governance', index: 1 },
    ],
  },
  {
    id: 'authorize',
    title: 'Authorize',
    text: 'A policy engine evaluates each tool call against written policies.',
    evidence: [{ kind: 'capability', capabilityId: 'policy' }],
  },
  {
    id: 'screen',
    title: 'Screen',
    text: 'A guardrail screens content on its way to a model or a tool, or on its way back.',
    evidence: [{ kind: 'security', controlId: 'guardrails' }],
  },
  {
    id: 'trace',
    title: 'Trace',
    text: 'What happened can be read afterwards from logs, metrics or traces.',
    evidence: [{ kind: 'capability', capabilityId: 'observability' }],
  },
  {
    id: 'evaluate',
    title: 'Evaluate',
    text: 'A pipeline evaluates an agent as part of its release.',
    evidence: [{ kind: 'capability', capabilityId: 'delivery' }],
  },
  {
    id: 'attribute',
    title: 'Attribute',
    text: 'Spend is held against a budget and traced to what caused it.',
    evidence: [{ kind: 'capability', capabilityId: 'cost' }],
  },
  {
    id: 'contain',
    title: 'Contain',
    text: 'One agent can be stopped while the others keep running.',
    evidence: [{ kind: 'control', questionId: 'readiness', index: 2 }],
  },
];

/** One project that shows a step. */
export interface StepProject {
  projectId: ProjectId;
  /** The posture of the matrix cell behind it. Absent when a control of the concept page stands behind it. */
  posture?: Posture;
  /** Set when the project shows the step only with something a deployment has to switch on. */
  condition?: string;
  /** The lines of the repository that state it. */
  sources: Source[];
}

/** Where on this site the reader can compare the projects for a step. */
export interface StepComparison {
  /** `capability` opens a row of the capability matrix, `security` a row of the security controls. */
  kind: 'capability' | 'security' | 'question';
  /** The row's id, or the question's. */
  id: string;
  /** Name of the row or of the question. */
  name: string;
}

export interface ResolvedStep extends GovernStep {
  /** 1 for the first step. */
  number: number;
  /** In the order of `projects`. */
  shownBy: StepProject[];
  compare: StepComparison[];
}

function implemented(cell: MatrixCell): boolean {
  return cell.posture !== 'not-applicable' && cell.posture !== 'outside-envelope';
}

function cellSources(cell: MatrixCell): Source[] {
  return [...(cell.source ? [cell.source] : []), ...(cell.evidence ?? [])];
}

function fromCells(cells: Record<ProjectId, MatrixCell>, only?: ProjectId[]): StepProject[] {
  return projects
    .filter((project) => implemented(cells[project.id]) && (!only || only.includes(project.id)))
    .map((project) => ({
      projectId: project.id,
      posture: cells[project.id].posture,
      sources: cellSources(cells[project.id]),
    }));
}

function resolveEvidence(step: GovernStep, evidence: GovernEvidence): { shownBy: StepProject[]; compare: StepComparison } {
  switch (evidence.kind) {
    case 'capability': {
      const row = capabilityMatrix.find((entry) => entry.capabilityId === evidence.capabilityId);
      const capability = capabilities.find((entry) => entry.id === evidence.capabilityId);
      if (!row || !capability) throw new Error(`Step "${step.id}" names an unknown capability "${evidence.capabilityId}"`);
      return {
        shownBy: fromCells(row.cells, evidence.projectIds),
        compare: { kind: 'capability', id: capability.id, name: capability.name },
      };
    }
    case 'security': {
      const row = securityMatrix.find((entry) => entry.id === evidence.controlId);
      if (!row) throw new Error(`Step "${step.id}" names an unknown security control "${evidence.controlId}"`);
      return { shownBy: fromCells(row.cells), compare: { kind: 'security', id: row.id, name: row.name } };
    }
    case 'control': {
      const question = platformQuestions.find((entry) => entry.id === evidence.questionId);
      const control = question?.controls[evidence.index];
      if (!question || !control) throw new Error(`Step "${step.id}" names a control that the concept page does not list`);
      return {
        shownBy: control.projectIds.map((projectId) => ({
          projectId,
          condition: control.condition,
          sources: [control.source],
        })),
        compare: { kind: 'question', id: question.id, name: question.title },
      };
    }
  }
}

export function resolveStep(step: GovernStep, index: number): ResolvedStep {
  const resolved = step.evidence.map((evidence) => resolveEvidence(step, evidence));
  const shownBy = resolved.flatMap((entry) => entry.shownBy);
  const order = projects.map((project) => project.id);
  const compare = resolved
    .map((entry) => entry.compare)
    .filter((entry, position, all) => all.findIndex((other) => other.kind === entry.kind && other.id === entry.id) === position);
  return {
    ...step,
    number: index + 1,
    shownBy: [...shownBy].sort((a, b) => order.indexOf(a.projectId) - order.indexOf(b.projectId)),
    compare,
  };
}

/** The eight steps with the projects that show them. */
export function resolvedGovernPath(): ResolvedStep[] {
  return governPath.map(resolveStep);
}
