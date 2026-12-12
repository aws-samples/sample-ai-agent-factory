/**
 * Invariants of the three lines under the header of a project page: each is read from the routes,
 * the three questions and the capability matrix, and from nowhere else.
 */
import { describe, expect, it } from 'vitest';

import { adoptionRoutes, implementsCapability, roleOnRoute } from './adoptionRoutes';
import { projects, type ProjectId } from './data';
import { capabilityMatrix } from './matrix';
import { platformQuestions } from './platformPicture';
import { byPosture, neighbourPhrase, questionsAnsweredBy, whereItFits, whereItFitsNote, type AnsweredQuestion } from './whereItFits';

const PROJECT_IDS = projects.map((project) => project.id);

describe('where it fits', () => {
  it.each(PROJECT_IDS)('%s: the routes on its page are the routes that name the project', (projectId) => {
    const naming = adoptionRoutes
      .filter((route) => [route.start.projectId, route.practice.projectId, ...route.beside.map((entry) => entry.projectId)].includes(projectId))
      .map((route) => route.id);
    expect(whereItFits(projectId).routes.map(({ route }) => route.id)).toEqual(naming);
    expect(naming.length).toBeGreaterThan(0);
  });

  it.each(PROJECT_IDS)('%s: every capability under a question is one its column of the matrix implements', (projectId) => {
    const answers = questionsAnsweredBy(projectId);
    expect(answers.length).toBeGreaterThan(0);
    for (const { question, capabilities } of answers) {
      expect(capabilities.length, question.id).toBeGreaterThan(0);
      for (const capability of capabilities) {
        expect(question.capabilityIds, question.id).toContain(capability.id);
        const cell = capabilityMatrix.find((row) => row.capabilityId === capability.id)?.cells[projectId];
        expect(cell, capability.id).toBeDefined();
        if (!cell) continue;
        expect(implementsCapability(cell), `${projectId} ${capability.id}`).toBe(true);
        expect(capability.posture).toBe(cell.posture);
      }
    }
  });

  it('leaves out a question for which a project has nothing to show', () => {
    const answered = (projectId: ProjectId) => questionsAnsweredBy(projectId).map(({ question }) => question.id);
    const every = platformQuestions.map((question) => question.id);
    expect(answered('workshop')).toEqual(every);
    expect(answered('self-service')).toEqual(every);
    // The MCP Gateway governs tool calls: it has no runtime, no delivery pipeline and no cost controls.
    expect(answered('mcp-gateway')).toEqual(['governance']);
    expect(answered('blueprint')).toEqual(every);
  });

  it('says so where a project shows a capability as an illustration', () => {
    // The Workshop teaches; nothing in it is positioned as a production control.
    for (const { capabilities } of questionsAnsweredBy('workshop')) {
      for (const capability of capabilities) expect(capability.posture, capability.id).toBe('illustrative');
    }
  });

  it.each(PROJECT_IDS)('%s: an answer groups its capabilities by posture, each capability once', (projectId) => {
    for (const answer of questionsAnsweredBy(projectId)) {
      const groups = byPosture(answer);
      expect(groups.flatMap((group) => group.capabilities.map((capability) => capability.id)).sort()).toEqual(
        answer.capabilities.map((capability) => capability.id).sort(),
      );
      expect(new Set(groups.map((group) => group.posture)).size, answer.question.id).toBe(groups.length);
      for (const group of groups) {
        for (const capability of group.capabilities) expect(capability.posture, capability.id).toBe(group.posture);
      }
    }
  });

  it('keeps the posture groups in the order each posture first appears', () => {
    const question = platformQuestions[0];
    if (!question) throw new Error('no question');
    const answer: AnsweredQuestion = {
      question,
      capabilities: [
        { id: 'a', name: 'A', posture: 'enforced' },
        { id: 'b', name: 'B', posture: 'advisory' },
        { id: 'c', name: 'C', posture: 'enforced' },
      ],
    };
    expect(byPosture(answer).map((group) => [group.posture, group.capabilities.map((capability) => capability.id)])).toEqual([
      ['enforced', ['a', 'c']],
      ['advisory', ['b']],
    ]);
  });

  it.each(PROJECT_IDS)('%s: the projects beside it are on its routes, and it is not among them', (projectId) => {
    const { routes, neighbours } = whereItFits(projectId);
    const served = routes.map(({ route }) => route.number);
    expect(neighbours.length).toBeGreaterThan(0);
    // One entry per project, however many routes the two share.
    expect(new Set(neighbours.map((neighbour) => neighbour.projectId)).size).toBe(neighbours.length);
    for (const neighbour of neighbours) {
      expect(neighbour.projectId).not.toBe(projectId);
      expect(neighbour.roles.length, neighbour.projectId).toBeGreaterThan(0);
      for (const { role, routeNumbers } of neighbour.roles) {
        expect(routeNumbers.length, `${neighbour.projectId} ${role}`).toBeGreaterThan(0);
        for (const number of routeNumbers) {
          expect(served, `${neighbour.projectId} on route ${number}`).toContain(number);
          const route = adoptionRoutes.find((entry) => entry.number === number);
          expect(route && roleOnRoute(route, neighbour.projectId), `${neighbour.projectId} on route ${number}`).toBe(role);
        }
      }
    }
  });

  it.each(PROJECT_IDS)('%s: no project on one of its routes is left out', (projectId) => {
    const { routes, neighbours } = whereItFits(projectId);
    for (const { route } of routes) {
      for (const other of PROJECT_IDS.filter((id) => id !== projectId)) {
        const role = roleOnRoute(route, other);
        const listed =
          neighbours.find((neighbour) => neighbour.projectId === other)?.roles.find((entry) => entry.role === role)?.routeNumbers ?? [];
        expect(listed.includes(route.number), `${other} on route ${route.number}`).toBe(role !== undefined);
      }
    }
  });

  it('says what a neighbour is, and on which routes', () => {
    const phrases = (projectId: ProjectId) =>
      Object.fromEntries(whereItFits(projectId).neighbours.map((neighbour) => [neighbour.projectId, neighbourPhrase(neighbour)]));
    // The Workshop is the hands-on part of every route, so its page names the three starting projects.
    expect(phrases('workshop')).toEqual({
      'mcp-gateway': 'the starting point of route 1; alongside on routes 2 and 3',
      'self-service': 'the starting point of route 2',
      blueprint: 'the starting point of route 3',
    });
    expect(phrases('self-service')).toEqual({
      workshop: 'hands-on practice for route 2',
      'mcp-gateway': 'alongside on route 2',
    });
  });

  it('says whose reading the lines are, without a number', () => {
    expect(whereItFitsNote).toMatch(/this site's reading/);
    expect(whereItFitsNote).not.toMatch(/\d/);
  });
});
