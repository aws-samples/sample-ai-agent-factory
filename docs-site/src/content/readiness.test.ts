/**
 * Invariants of the production readiness self-check.
 *
 * A statement is this site's wording, and what stands behind it is read from data that
 * `facts.test.ts` and `projects/projects.test.ts` already check against the repository. This file
 * holds what is particular to the list: its shape, that every statement resolves to a project and
 * a quoted source, that the score and the summary are counted, and that the wording names no
 * project and promises no result.
 */
import { describe, expect, it } from 'vitest';

import { projects } from './data';
import { platformQuestions } from './platformPicture';
import {
  nextStatements,
  READINESS_TOTAL,
  readinessGroups,
  readinessLead,
  readinessNote,
  readinessScore,
  readinessStatements,
  readinessSummary,
  readinessTitle,
  resolveStatement,
  whereShown,
} from './readiness';

const groups = readinessGroups();
const everyId = readinessStatements.map((statement) => statement.id);
const NONE: ReadonlySet<string> = new Set();
const ALL: ReadonlySet<string> = new Set(everyId);

describe('readiness self-check', () => {
  it('has fifteen statements, five under each of the three questions, as its lead says', () => {
    expect(READINESS_TOTAL).toBe(15);
    expect(groups.map((group) => group.question.id)).toEqual(platformQuestions.map((question) => question.id));
    expect(groups).toHaveLength(3);
    for (const group of groups) expect(group.statements, group.question.id).toHaveLength(5);
    expect(readinessLead).toMatch(/^Fifteen statements in three groups\./);
  });

  it('gives every statement a unique id that starts with its question', () => {
    expect(new Set(everyId).size).toBe(everyId.length);
    for (const statement of readinessStatements) {
      expect(statement.id.startsWith(`${statement.questionId}-`), statement.id).toBe(true);
      expect(statement.id).toMatch(/^[a-z]+(?:-[a-z]+)+$/);
    }
  });

  it('uses no control, row, fact or rule for two statements', () => {
    const bases = readinessStatements.map((statement) => `${statement.questionId}:${JSON.stringify(statement.basis)}`);
    expect(new Set(bases).size).toBe(bases.length);
    // Every control the concept page lists under a question is behind one statement of that question.
    for (const question of platformQuestions) {
      const indexes = readinessStatements
        .filter((statement) => statement.questionId === question.id && statement.basis.kind === 'control')
        .map((statement) => (statement.basis.kind === 'control' ? statement.basis.index : -1))
        .sort();
      expect(indexes, question.id).toEqual(question.controls.map((_, index) => index));
    }
  });

  it('resolves every statement to at least one project and to quoted sources', () => {
    for (const statement of readinessStatements.map(resolveStatement)) {
      expect(statement.projectIds.length, statement.id).toBeGreaterThan(0);
      for (const id of statement.projectIds) expect(projects.some((project) => project.id === id), statement.id).toBe(true);
      expect(new Set(statement.projectIds).size, statement.id).toBe(statement.projectIds.length);
      expect(statement.behind.trim(), statement.id).not.toBe('');
      expect(statement.sources.length, statement.id).toBeGreaterThan(0);
      for (const source of statement.sources) {
        expect(source.file ?? source.url, statement.id).toBeTruthy();
        if (source.file) expect(source.quote, `${statement.id} cites ${source.file} without a quote`).toBeTruthy();
      }
    }
  });

  it('says where a control is shown, with its condition', () => {
    const byId = new Map(groups.flatMap((group) => group.statements).map((statement) => [statement.id, statement]));
    const central = byId.get('governance-central-read');
    expect(central && whereShown(central)).toBe('Blueprint, with the optional portal');
    const policy = byId.get('governance-policy');
    expect(policy && whereShown(policy)).toBe('MCP Gateway');
    const registry = byId.get('readiness-registry');
    expect(registry && whereShown(registry)).toBe('Workshop, Self-Service, Blueprint');
  });

  it('words a statement about the reader, with no project name and no number', () => {
    for (const statement of readinessStatements) {
      expect(statement.text.endsWith('.'), statement.id).toBe(true);
      expect(statement.text, statement.id).not.toMatch(/\d/);
      for (const project of projects) {
        expect(statement.text, statement.id).not.toContain(project.shortName);
        expect(statement.text, statement.id).not.toContain(project.name);
      }
    }
  });

  it('says what the list is not, and promises no level, grade or certificate', () => {
    expect(readinessTitle).toBe('Check yourself: production readiness');
    expect(readinessNote).toMatch(/not an assessment/);
    expect(readinessNote).toMatch(/nothing is stored and nothing is sent/);
    for (const text of [readinessTitle, readinessLead, ...readinessStatements.map((statement) => statement.text)]) {
      expect(text).not.toMatch(/\b(?:maturity|certif\w*|compliant|compliance|grade|level \d)\b/i);
    }
  });

  it('counts the score for each group and for all', () => {
    expect(readinessScore(NONE)).toMatchObject({ total: 15, ticked: 0 });
    expect(readinessScore(ALL)).toMatchObject({ total: 15, ticked: 15 });
    const some = new Set(['readiness-pipeline', 'readiness-stop', 'governance-audit', 'not-a-statement']);
    const score = readinessScore(some);
    expect(score.ticked).toBe(3);
    expect(score.groups.map((group) => [group.questionId, group.ticked, group.total])).toEqual([
      ['readiness', 2, 5],
      ['cost', 0, 5],
      ['governance', 1, 5],
    ]);
  });

  it('proposes open statements in turn, so that no group with something open is left out', () => {
    expect(nextStatements(NONE).map((statement) => statement.id)).toEqual([
      'readiness-pipeline',
      'cost-attribution',
      'governance-policy',
    ]);
    expect(nextStatements(ALL)).toEqual([]);
    // A whole group is done: its turn goes to the next open statement of the others.
    const readinessDone = new Set(everyId.filter((id) => id.startsWith('readiness-')));
    expect(nextStatements(readinessDone).map((statement) => statement.id)).toEqual([
      'cost-attribution',
      'governance-policy',
      'cost-gateway',
    ]);
    // One statement left: it is the only proposal.
    const oneLeft = new Set(everyId.filter((id) => id !== 'cost-estimate'));
    expect(nextStatements(oneLeft).map((statement) => statement.id)).toEqual(['cost-estimate']);
    expect(nextStatements(NONE, 5)).toHaveLength(5);
    for (const statement of nextStatements(readinessDone, 15)) expect(readinessDone.has(statement.id)).toBe(false);
  });

  it('writes a summary that holds the score and every open statement, and nothing else', () => {
    const empty = readinessSummary(NONE, 'Example site');
    expect(empty.split('\n')[0]).toBe('Production readiness self-check (Example site)');
    expect(empty).toContain('True today: 0 of 15');
    expect(empty).toContain('Production readiness 0 of 5 | Cost 0 of 5 | Governance 0 of 5');
    expect(empty.split('\n').filter((line) => line.startsWith('- ['))).toHaveLength(15);
    expect(empty).toContain('- [Governance] A tool call is refused unless a policy allows it. (in this repository: MCP Gateway)');

    const full = readinessSummary(ALL, 'Example site');
    expect(full).toContain('True today: 15 of 15');
    expect(full).not.toContain('Open:');
    expect(full.split('\n').filter((line) => line.startsWith('- ['))).toHaveLength(0);

    // No address, no date and no name of a person: the summary is what the page shows.
    for (const text of [empty, full]) expect(text).not.toMatch(/https?:|@|\d{4}-\d{2}/);
  });
});
