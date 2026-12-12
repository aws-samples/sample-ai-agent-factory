/**
 * The production readiness self-check on the Security page.
 *
 * Fifteen statements a team answers about its own platform, five under each of the three questions
 * of the concept page (`platformQuestions`). A statement is this site's wording. What stands behind
 * it is not: every statement points at something the repository already states, and takes the
 * projects and the sources from there. Nothing about a project is written in this module.
 *
 * It is a list for a team's own use. It has no levels and it grades nothing.
 */
import { capabilities, projects, type ProjectId } from './data';
import { FACT_LABELS, facts, type ProjectFacts, type Source } from './facts';
import { capabilityMatrix, securityMatrix, type MatrixCell, type SecurityControlId } from './matrix';
import { platformQuestions, type PlatformQuestion } from './platformPicture';
import { portalRules } from './projects/blueprint-portal';

export type QuestionId = PlatformQuestion['id'];

/** What in the repository stands behind a statement. */
export type StatementBasis =
  /** A control listed under the same question on the concept page, by its position there. */
  | { kind: 'control'; index: number }
  /** A row of the capability matrix: every project whose cell has the capability. */
  | { kind: 'capability'; capabilityId: string }
  /** A row of the security matrix: every project whose cell has the control. */
  | { kind: 'security'; controlId: SecurityControlId }
  /** A fact every project page carries, for every project that documents it. */
  | { kind: 'fact'; factKey: keyof ProjectFacts }
  /** A rule the Blueprint's optional portal keeps. */
  | { kind: 'portal-rule'; ruleId: string };

export interface ReadinessStatement {
  /** Stable id: the question, a dash, and a word for the statement. */
  id: string;
  questionId: QuestionId;
  /** The statement, true or not of the reader's own platform today. */
  text: string;
  basis: StatementBasis;
}

export const readinessTitle = 'Check yourself: production readiness';

/** Says what the list is and what it is not. */
export const readinessLead =
  'Fifteen statements in three groups. Tick what is true of your own platform today. Each one names where this repository shows the control behind it, so an open statement comes with a place to start.';

export const readinessNote =
  'A list for your own use. It is not an assessment, it has no levels, and it certifies nothing. Your ticks stay in this page: nothing is stored and nothing is sent, so they are gone when you reload or close it.';

/** Shown in a browser that runs no script, where nothing can count the ticks. */
export const readinessNoScriptNote =
  'Counting the ticks takes JavaScript, and this browser runs none. The list works as a list: the boxes can be ticked, and no score, summary or print is offered.';

export const readinessStatements: ReadinessStatement[] = [
  // Production readiness
  {
    id: 'readiness-pipeline',
    questionId: 'readiness',
    text: 'An agent reaches production only through a pipeline.',
    basis: { kind: 'control', index: 0 },
  },
  {
    id: 'readiness-evaluation',
    questionId: 'readiness',
    text: 'A release is approved on evaluation results, not on a green build alone.',
    basis: { kind: 'control', index: 1 },
  },
  {
    id: 'readiness-stop',
    questionId: 'readiness',
    text: 'One agent can be stopped while the others keep running.',
    basis: { kind: 'control', index: 2 },
  },
  {
    id: 'readiness-registry',
    questionId: 'readiness',
    text: 'Every agent and every tool is in a registry before anyone else uses it.',
    basis: { kind: 'capability', capabilityId: 'registry' },
  },
  {
    id: 'readiness-teardown',
    questionId: 'readiness',
    text: 'Teardown has been run once, and what it leaves in the account is known.',
    basis: { kind: 'fact', factKey: 'teardown' },
  },
  // Cost
  {
    id: 'cost-attribution',
    questionId: 'cost',
    text: 'Spend can be read by application, by agent and by tenant.',
    basis: { kind: 'control', index: 0 },
  },
  {
    id: 'cost-gateway',
    questionId: 'cost',
    text: 'Model calls pass one gateway where budgets and limits apply.',
    basis: { kind: 'control', index: 1 },
  },
  {
    id: 'cost-shared-layer',
    questionId: 'cost',
    text: 'A new agent starts on the shared layer and builds none of it again.',
    basis: { kind: 'control', index: 2 },
  },
  {
    id: 'cost-budget',
    questionId: 'cost',
    text: 'A budget exists for what runs agents, and a breach is noticed.',
    basis: { kind: 'capability', capabilityId: 'cost' },
  },
  {
    id: 'cost-estimate',
    questionId: 'cost',
    text: 'What the platform costs to run is estimated before the first agent ships.',
    basis: { kind: 'fact', factKey: 'cost' },
  },
  // Governance
  {
    id: 'governance-policy',
    questionId: 'governance',
    text: 'A tool call is refused unless a policy allows it.',
    basis: { kind: 'control', index: 0 },
  },
  {
    id: 'governance-approval',
    questionId: 'governance',
    text: 'A record is approved by someone other than its author.',
    basis: { kind: 'control', index: 1 },
  },
  {
    id: 'governance-audit',
    questionId: 'governance',
    text: 'Every tool call leaves a record of who called which tool.',
    basis: { kind: 'control', index: 2 },
  },
  {
    id: 'governance-guardrail',
    questionId: 'governance',
    text: 'A guardrail screens what reaches a model or a tool.',
    basis: { kind: 'security', controlId: 'guardrails' },
  },
  {
    id: 'governance-central-read',
    questionId: 'governance',
    text: 'Reading every account from one place gives no way to change one from there.',
    basis: { kind: 'portal-rule', ruleId: 'no-cell-mutation' },
  },
];

/** A statement with what stands behind it, read from the repository's own data. */
export interface ResolvedStatement extends ReadinessStatement {
  /** The projects where the control can be seen. */
  projectIds: ProjectId[];
  /** Set when the control needs something a deployment has to switch on. */
  condition?: string;
  /** Short name of what stands behind the statement, for the summary and the page. */
  behind: string;
  /** The lines of the repository that state it, one or more for each project. */
  sources: Source[];
}

function implemented(cell: MatrixCell): boolean {
  return cell.posture !== 'not-applicable' && cell.posture !== 'outside-envelope';
}

function cellSources(cell: MatrixCell): Source[] {
  return [...(cell.source ? [cell.source] : []), ...(cell.evidence ?? [])];
}

function fromRow(cells: Record<ProjectId, MatrixCell>): { projectIds: ProjectId[]; sources: Source[] } {
  const having = projects.filter((project) => implemented(cells[project.id]));
  return {
    projectIds: having.map((project) => project.id),
    sources: having.flatMap((project) => cellSources(cells[project.id])),
  };
}

/** Look up a question by id. */
export function getQuestion(id: QuestionId): PlatformQuestion {
  const question = platformQuestions.find((entry) => entry.id === id);
  if (!question) throw new Error(`Unknown question "${id}"`);
  return question;
}

export function resolveStatement(statement: ReadinessStatement): ResolvedStatement {
  const { basis } = statement;
  switch (basis.kind) {
    case 'control': {
      const control = getQuestion(statement.questionId).controls[basis.index];
      if (!control) throw new Error(`"${statement.id}" names control ${basis.index}, which its question does not have`);
      return {
        ...statement,
        projectIds: control.projectIds,
        condition: control.condition,
        behind: control.text,
        sources: [control.source],
      };
    }
    case 'capability': {
      const row = capabilityMatrix.find((entry) => entry.capabilityId === basis.capabilityId);
      const capability = capabilities.find((entry) => entry.id === basis.capabilityId);
      if (!row || !capability) throw new Error(`"${statement.id}" names an unknown capability "${basis.capabilityId}"`);
      return { ...statement, ...fromRow(row.cells), behind: `${capability.name} in the capability matrix` };
    }
    case 'security': {
      const row = securityMatrix.find((entry) => entry.id === basis.controlId);
      if (!row) throw new Error(`"${statement.id}" names an unknown security control "${basis.controlId}"`);
      return { ...statement, ...fromRow(row.cells), behind: `${row.name} in the security controls` };
    }
    case 'fact': {
      const documented = projects.filter((project) => {
        const fact = facts[project.id][basis.factKey];
        return !fact.notDocumented && fact.source !== undefined;
      });
      return {
        ...statement,
        projectIds: documented.map((project) => project.id),
        behind: `${FACT_LABELS[basis.factKey]}, where a project documents it`,
        sources: documented.flatMap((project) => {
          const fact = facts[project.id][basis.factKey];
          return [...(fact.source ? [fact.source] : []), ...(fact.evidence ?? [])];
        }),
      };
    }
    case 'portal-rule': {
      const rule = portalRules.find((entry) => entry.id === basis.ruleId);
      if (!rule) throw new Error(`"${statement.id}" names an unknown portal rule "${basis.ruleId}"`);
      return {
        ...statement,
        projectIds: ['blueprint'],
        condition: 'with the optional portal',
        behind: rule.text,
        sources: rule.sources,
      };
    }
  }
}

/** One question with its five statements. */
export interface ReadinessGroup {
  question: PlatformQuestion;
  statements: ResolvedStatement[];
}

/** The three groups, in the order of the concept page. */
export function readinessGroups(): ReadinessGroup[] {
  return platformQuestions.map((question) => ({
    question,
    statements: readinessStatements.filter((statement) => statement.questionId === question.id).map(resolveStatement),
  }));
}

/** Number of statements, for "n of 15". */
export const READINESS_TOTAL = readinessStatements.length;

/** How many statements of each group are ticked, and of all. */
export interface ReadinessScore {
  total: number;
  ticked: number;
  groups: Array<{ questionId: QuestionId; title: string; ticked: number; total: number }>;
}

export function readinessScore(ticked: ReadonlySet<string>, groups: ReadinessGroup[] = readinessGroups()): ReadinessScore {
  const perGroup = groups.map((group) => ({
    questionId: group.question.id,
    title: group.question.title,
    ticked: group.statements.filter((statement) => ticked.has(statement.id)).length,
    total: group.statements.length,
  }));
  return {
    total: perGroup.reduce((sum, group) => sum + group.total, 0),
    ticked: perGroup.reduce((sum, group) => sum + group.ticked, 0),
    groups: perGroup,
  };
}

/**
 * Up to `limit` open statements to take on next: the first open one of each group in turn, then the
 * second of each, so that no group is left out while another has something open.
 */
export function nextStatements(
  ticked: ReadonlySet<string>,
  limit = 3,
  groups: ReadinessGroup[] = readinessGroups(),
): ResolvedStatement[] {
  const open = groups.map((group) => group.statements.filter((statement) => !ticked.has(statement.id)));
  const next: ResolvedStatement[] = [];
  const longest = Math.max(0, ...open.map((list) => list.length));
  for (let position = 0; position < longest && next.length < limit; position += 1) {
    for (const list of open) {
      const statement = list[position];
      if (statement && next.length < limit) next.push(statement);
    }
  }
  return next;
}

function projectNames(ids: ProjectId[]): string {
  return ids.map((id) => projects.find((project) => project.id === id)?.shortName ?? id).join(', ');
}

/** Where the repository shows a statement's control, in words: "Blueprint, with the optional portal". */
export function whereShown(statement: ResolvedStatement): string {
  const names = projectNames(statement.projectIds);
  return statement.condition ? `${names}, ${statement.condition}` : names;
}

/** The result as plain text, for the clipboard. It holds what the page shows and nothing else. */
export function readinessSummary(ticked: ReadonlySet<string>, siteName: string, groups: ReadinessGroup[] = readinessGroups()): string {
  const score = readinessScore(ticked, groups);
  const lines = [
    `Production readiness self-check (${siteName})`,
    `True today: ${score.ticked} of ${score.total}`,
    score.groups.map((group) => `${group.title} ${group.ticked} of ${group.total}`).join(' | '),
  ];
  const open = groups.flatMap((group) =>
    group.statements
      .filter((statement) => !ticked.has(statement.id))
      .map((statement) => `- [${group.question.title}] ${statement.text} (in this repository: ${whereShown(statement)})`),
  );
  if (open.length > 0) lines.push('', 'Open:', ...open);
  return lines.join('\n');
}
