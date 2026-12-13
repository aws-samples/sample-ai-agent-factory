/**
 * Invariants of the path "How an agent is governed and observed".
 *
 * The steps and their sentences are this site's reading. Which project shows a step is read from
 * the capability matrix, from the security matrix or from a control of the concept page, all of
 * which `facts.test.ts` checks against the repository. This file holds that every step resolves,
 * that a project is named once in a step with the sources that state it, and that a sentence names
 * no project and carries no number.
 */
import { describe, expect, it } from 'vitest';

import { capabilities, projects } from './data';
import { governPath, governPathLead, resolvedGovernPath } from './governPath';
import { capabilityMatrix, securityMatrix } from './matrix';
import { platformQuestions } from './platformPicture';

const steps = resolvedGovernPath();
const order = projects.map((project) => project.id);

describe('governed path', () => {
  it('has eight steps, as its lead says, with unique ids and one verb each', () => {
    expect(governPath).toHaveLength(8);
    expect(governPathLead).toMatch(/^Eight steps /);
    const ids = governPath.map((step) => step.id);
    expect(new Set(ids).size).toBe(ids.length);
    for (const step of governPath) {
      expect(step.title, step.id).toMatch(/^[A-Z][a-z]+$/);
      expect(step.id).toBe(step.title.toLowerCase());
    }
    expect(steps.map((step) => step.number)).toEqual(ids.map((_, index) => index + 1));
  });

  it('shows every step in at least one project, each project once, in the order of the site', () => {
    for (const step of steps) {
      const shown = step.shownBy.map((entry) => entry.projectId);
      expect(shown.length, step.id).toBeGreaterThan(0);
      expect(new Set(shown).size, `${step.id} names a project twice`).toBe(shown.length);
      expect(shown, step.id).toEqual([...shown].sort((a, b) => order.indexOf(a) - order.indexOf(b)));
    }
  });

  it('gives every project of a step the quoted lines that state it', () => {
    for (const step of steps) {
      for (const entry of step.shownBy) {
        expect(entry.sources.length, `${step.id} ${entry.projectId}`).toBeGreaterThan(0);
        for (const source of entry.sources) {
          expect(source.file ?? source.url, `${step.id} ${entry.projectId}`).toBeTruthy();
          if (source.file) expect(source.quote, `${step.id} ${entry.projectId} cites ${source.file} without a quote`).toBeTruthy();
        }
        // A posture comes from a matrix cell, a condition from a control of the concept page: never neither.
        expect(entry.posture !== undefined || step.evidence.some((evidence) => evidence.kind === 'control'), step.id).toBe(true);
      }
    }
  });

  it('reads a project from the row it points at, and from nowhere else', () => {
    for (const step of steps) {
      const expected = new Set<string>();
      for (const evidence of step.evidence) {
        if (evidence.kind === 'capability') {
          const row = capabilityMatrix.find((entry) => entry.capabilityId === evidence.capabilityId);
          expect(row, `${step.id} ${evidence.capabilityId}`).toBeDefined();
          for (const project of projects) {
            const posture = row?.cells[project.id].posture;
            const has = posture !== 'not-applicable' && posture !== 'outside-envelope';
            if (has && (!evidence.projectIds || evidence.projectIds.includes(project.id))) expected.add(project.id);
          }
          // A step never names a project whose cell does not have the capability.
          for (const id of evidence.projectIds ?? []) {
            const posture = row?.cells[id].posture;
            expect(posture !== 'not-applicable' && posture !== 'outside-envelope', `${step.id} names ${id}`).toBe(true);
          }
        } else if (evidence.kind === 'security') {
          const row = securityMatrix.find((entry) => entry.id === evidence.controlId);
          expect(row, `${step.id} ${evidence.controlId}`).toBeDefined();
          for (const project of projects) {
            const posture = row?.cells[project.id].posture;
            if (posture !== 'not-applicable' && posture !== 'outside-envelope') expected.add(project.id);
          }
        } else {
          const control = platformQuestions.find((question) => question.id === evidence.questionId)?.controls[evidence.index];
          expect(control, `${step.id} control ${evidence.index}`).toBeDefined();
          for (const id of control?.projectIds ?? []) expected.add(id);
        }
      }
      expect(new Set(step.shownBy.map((entry) => entry.projectId)), step.id).toEqual(expected);
    }
  });

  it('links every step to a row or a question the site has', () => {
    for (const step of steps) {
      expect(step.compare.length, step.id).toBeGreaterThan(0);
      for (const target of step.compare) {
        if (target.kind === 'capability') expect(capabilities.some((entry) => entry.id === target.id), step.id).toBe(true);
        else if (target.kind === 'security') expect(securityMatrix.some((entry) => entry.id === target.id), step.id).toBe(true);
        else expect(platformQuestions.some((entry) => entry.id === target.id), step.id).toBe(true);
        expect(target.name.trim(), step.id).not.toBe('');
      }
      const keys = step.compare.map((target) => `${target.kind}:${target.id}`);
      expect(new Set(keys).size, step.id).toBe(keys.length);
    }
  });

  it('words a step with no project name and no number', () => {
    for (const text of [governPathLead, ...governPath.flatMap((step) => [step.title, step.text])]) {
      expect(text, text).not.toMatch(/\d/);
      for (const project of projects) {
        expect(text, text).not.toContain(project.shortName);
        expect(text, text).not.toContain(project.name);
      }
    }
    for (const step of governPath) expect(step.text.endsWith('.'), step.id).toBe(true);
  });
});
