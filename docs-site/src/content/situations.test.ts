/**
 * Invariants of "By situation": every sentence resolves to a project, to a route that names that
 * project, to two pages of this site and to one sourced fact. The sentence itself is framing.
 */
import { describe, expect, it } from 'vitest';

import { PATHS } from '../paths';
import { roleOnRoute } from './adoptionRoutes';
import { projects } from './data';
import { resolveSituation, situationGroups, situations, situationsIn, situationsLead, type SituationStep } from './situations';
import { sitePaths } from './tracks';

/** Every route of the site a step may open: the fixed pages and the four project pages. */
const SITE_ROUTES = new Set<string>([...Object.values(PATHS), ...projects.map((project) => project.route)]);

function routeOf(step: SituationStep): string {
  return step.to.split('#')[0];
}

const resolved = situations.map(resolveSituation);

describe('by situation', () => {
  it('has eight sentences, four in each of the two groups', () => {
    expect(situationGroups.map((group) => group.id)).toEqual(['goal', 'today']);
    expect(situations).toHaveLength(8);
    for (const group of situationGroups) expect(situationsIn(group.id), group.id).toHaveLength(4);
    expect(new Set(situations.map((situation) => situation.id)).size).toBe(situations.length);
    expect(new Set(situations.map((situation) => situation.sentence)).size).toBe(situations.length);
  });

  it('uses ids that work as fragment ids', () => {
    for (const situation of situations) expect(situation.id).toMatch(/^[a-z][a-z0-9-]*$/);
  });

  it.each(resolved.map((situation) => [situation.id, situation] as const))('%s: resolves to a project and to routes that name it', (_id, situation) => {
    expect(sitePaths.map((path) => path.id)).toContain(situation.pathId);
    expect(situation.projectId).toBe(situation.path.projects[0]);
    expect(situation.routeIds.length).toBeGreaterThan(0);
    expect(new Set(situation.routeIds).size).toBe(situation.routeIds.length);
    // Every id resolves, and the routes come back in route order whatever order the situation wrote them in.
    expect(situation.routes.map((route) => route.id).sort()).toEqual([...situation.routeIds].sort());
    const numbers = situation.routes.map((route) => route.number);
    expect([...numbers].sort((a, b) => a - b)).toEqual(numbers);
    for (const route of situation.routes) {
      expect(roleOnRoute(route, situation.projectId), `${route.id} does not name ${situation.projectId}`).toBeDefined();
    }
  });

  it.each(resolved.map((situation) => [situation.id, situation] as const))('%s: both steps open a page of this site', (_id, situation) => {
    for (const step of [situation.firstStep, situation.then]) {
      expect(SITE_ROUTES.has(routeOf(step)), `${step.to} is not a route of the site`).toBe(true);
      expect(step.to.split('#').length, step.to).toBeLessThanOrEqual(2);
      expect(step.text.endsWith('.'), step.text).toBe(true);
      expect(step.text).not.toMatch(/\d/);
    }
    expect(situation.firstStep.to).not.toBe(situation.then.to);
  });

  it.each(resolved.map((situation) => [situation.id, situation] as const))('%s: what is good to know is a sourced fact of its project', (_id, situation) => {
    expect(situation.factLabel.trim()).not.toBe('');
    expect(situation.fact.notDocumented, 'the repository documents no value for this fact').toBeFalsy();
    expect(situation.fact.value.trim()).not.toBe('');
    expect(situation.fact.source, 'the fact has no source').toBeDefined();
  });

  it('does not answer two sentences with the same project and the same fact', () => {
    const answers = resolved.map((situation) => `${situation.projectId} ${situation.goodToKnow}`);
    expect(new Set(answers).size).toBe(answers.length);
  });
});

describe('framing', () => {
  const framing: Array<[string, string]> = [
    ['situationsLead', situationsLead],
    ...situationGroups.map((group): [string, string] => [`group ${group.id}`, group.title]),
    ...situations.map((situation): [string, string] => [situation.id, situation.sentence]),
  ];

  it.each(framing)('%s carries no number', (_where, text) => {
    expect(text.trim()).not.toBe('');
    expect(text).not.toMatch(/\d/);
  });

  it.each(situations.map((situation) => [situation.id, situation.sentence] as const))('%s: is a sentence that names no project', (_id, sentence) => {
    expect(sentence.endsWith('.')).toBe(true);
    for (const project of projects) {
      expect(sentence).not.toContain(project.shortName);
      expect(sentence).not.toContain(project.name);
    }
  });
});
