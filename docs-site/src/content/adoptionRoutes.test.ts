/**
 * Invariants of the three routes.
 *
 * `facts.test.ts` already reads every source pointer of `adoptionRoutes.ts` against the repository
 * (the file exists, the quote is word for word, the heading is real). This file holds what is
 * particular to the module: that who runs a capability is read from the capability matrix and from
 * nowhere else, that every sentence about a project quotes that project, and that the framing
 * carries no number.
 */
import { describe, expect, it } from 'vitest';

import {
  adoptionRoutes,
  getRoute,
  implementsCapability,
  listPhrase,
  modulesPhrase,
  roleOnRoute,
  ROUTE_OWNER_LABELS,
  ROUTE_ROLE_LABELS,
  routeCell,
  routeCells,
  routeNeighbours,
  routesChooserLead,
  routesLadder,
  routesLead,
  routesNote,
  routesNoteSources,
  routesServedBy,
  type AdoptionRoute,
  type RouteProject,
} from './adoptionRoutes';
import { capabilities, projects, type ProjectId } from './data';
import type { Source } from './facts';
import { capabilityMatrix } from './matrix';
import { storyChapters } from './platformPicture';
import { workshopTracks } from './tracks';

function folderOf(projectId: ProjectId): string {
  const project = projects.find((entry) => entry.id === projectId);
  if (!project) throw new Error(`unknown project ${projectId}`);
  return project.folder;
}

function expectQuoted(source: Source, where: string): void {
  expect(source.file, `${where} cites no file`).toBeTruthy();
  expect(source.quote, `${where} has no quote`).toBeTruthy();
}

/** Every sentence of a route that states something about a project, with where it stands. */
function statements(route: AdoptionRoute): Array<[string, RouteProject]> {
  return [
    [`${route.id} start`, route.start],
    [`${route.id} practice`, route.practice],
    ...route.beside.map((entry, index): [string, RouteProject] => [`${route.id} beside ${index + 1}`, entry]),
    [`${route.id} next`, route.next],
  ];
}

/** Every sentence of the module that is framing: the site's reading, not a statement about a project. */
const FRAMING: Array<[string, string]> = [
  ['routesLead', routesLead],
  ['routesChooserLead', routesChooserLead],
  ['routesNote', routesNote],
  ['routesLadder.title', routesLadder.title],
  ['routesLadder.lead', routesLadder.lead],
  ...adoptionRoutes.flatMap((route): Array<[string, string]> => [
    [`${route.id}.name`, route.name],
    [`${route.id}.shortName`, route.shortName],
    [`${route.id}.fits`, route.fits],
  ]),
];

describe('the three routes', () => {
  it('are three, numbered in the order they are shown', () => {
    expect(adoptionRoutes.map((route) => route.id)).toEqual(['own-stack', 'managed-runtime', 'managed-platform']);
    expect(adoptionRoutes.map((route) => route.number)).toEqual([1, 2, 3]);
    expect(new Set(adoptionRoutes.map((route) => route.name)).size).toBe(3);
    expect(new Set(adoptionRoutes.map((route) => route.shortName)).size).toBe(3);
    for (const route of adoptionRoutes) expect(getRoute(route.id)).toBe(route);
  });

  it('start from three different projects', () => {
    expect(adoptionRoutes.map((route) => route.start.projectId)).toEqual(['mcp-gateway', 'self-service', 'blueprint']);
  });

  it('are ordered from the least the samples run to the most', () => {
    const inSample = adoptionRoutes.map((route) => routeCells(route).filter((cell) => cell.owner === 'sample').length);
    expect([...inSample].sort((a, b) => a - b)).toEqual(inSample);
    expect(new Set(inSample).size, 'two routes leave the same number of capabilities with the reader').toBe(inSample.length);
  });

  it('have a visible label for each owner and each role', () => {
    expect(Object.keys(ROUTE_OWNER_LABELS).sort()).toEqual(['reader', 'sample']);
    expect(Object.keys(ROUTE_ROLE_LABELS).sort()).toEqual(['beside', 'practice', 'start']);
  });
});

describe('who runs a capability on a route', () => {
  it.each(adoptionRoutes.map((route) => [route.id, route] as const))('%s: lists every capability once, in matrix order', (_id, route) => {
    expect(routeCells(route).map((cell) => cell.capabilityId)).toEqual(capabilities.map((capability) => capability.id));
  });

  it.each(adoptionRoutes.map((route) => [route.id, route] as const))(
    '%s: every cell is the cell of its starting project in the capability matrix',
    (_id, route) => {
      for (const row of capabilityMatrix) {
        const cell = routeCell(route, row.capabilityId);
        // The same object, not a copy: nothing about a capability on a route is written down twice.
        expect(cell.cell, row.capabilityId).toBe(row.cells[route.start.projectId]);
        expect(cell.projectId).toBe(route.start.projectId);
        expect(cell.capabilityName).toBe(capabilities.find((capability) => capability.id === row.capabilityId)?.name);
      }
    },
  );

  it.each(adoptionRoutes.map((route) => [route.id, route] as const))(
    '%s: claims no capability the project calls not applicable or outside its envelope',
    (_id, route) => {
      for (const cell of routeCells(route)) {
        const implemented = cell.cell.posture !== 'not-applicable' && cell.cell.posture !== 'outside-envelope';
        expect(implementsCapability(cell.cell), cell.capabilityId).toBe(implemented);
        expect(cell.owner, cell.capabilityId).toBe(implemented ? 'sample' : 'reader');
      }
    },
  );

  it('gives the contract for every capability that stays with the reader, and only for those', () => {
    for (const route of adoptionRoutes) {
      for (const cell of routeCells(route)) {
        const contract = capabilities.find((capability) => capability.id === cell.capabilityId)?.contractNote;
        if (cell.owner === 'reader') {
          expect(contract, `${cell.capabilityId} has no contract note`).toBeTruthy();
          expect(cell.contract, `${route.id} ${cell.capabilityId}`).toBe(contract);
        } else {
          expect(cell.contract, `${route.id} ${cell.capabilityId}`).toBeUndefined();
        }
      }
    }
  });

  it('holds what the starting sentences say about the matrix', () => {
    // "It brings no agent runtime."
    expect(routeCell(getRoute('own-stack'), 'runtime').owner).toBe('reader');
    // "a gateway you already operate stays in front of your models": the sample has no model gateway.
    expect(routeCell(getRoute('managed-runtime'), 'llm-gateway').owner).toBe('reader');
    expect(routeCell(getRoute('managed-runtime'), 'runtime').owner).toBe('sample');
    // "The Blueprint implements every capability of the matrix".
    expect(routeCells(getRoute('managed-platform')).every((cell) => cell.owner === 'sample')).toBe(true);
  });
});

describe('what a route says about a project', () => {
  const all = adoptionRoutes.flatMap(statements);

  it.each(all)('%s: quotes a file of the project it names', (where, statement) => {
    expect(statement.text.trim()).not.toBe('');
    expect(statement.text.endsWith('.'), `${where} is a sentence`).toBe(true);
    expect(statement.sources.length, where).toBeGreaterThan(0);
    const folder = folderOf(statement.projectId);
    for (const [index, source] of statement.sources.entries()) {
      expectQuoted(source, `${where} source ${index + 1}`);
      expect(source.file?.startsWith(`${folder}/`), `${where} cites ${source.file}`).toBe(true);
    }
  });

  it('tries every route in the Workshop, in modules the Workshop has', () => {
    const known = new Set(workshopTracks.flatMap((track) => track.modules));
    for (const route of adoptionRoutes) {
      expect(route.practice.projectId, route.id).toBe('workshop');
      expect(route.practice.modules.length, route.id).toBeGreaterThan(0);
      for (const module of route.practice.modules) {
        expect(known.has(module), `${route.id} names ${module}`).toBe(true);
        // "Module 3a" is written "3a" in the sentence.
        expect(route.practice.text, `${route.id} does not mention ${module}`).toContain(module.replace('Module ', ''));
      }
    }
  });

  it('writes a list the way a sentence does', () => {
    expect(listPhrase([])).toBe('');
    expect(listPhrase(['a'])).toBe('a');
    expect(listPhrase(['a', 'b'])).toBe('a and b');
    expect(listPhrase(['a', 'b', 'c'])).toBe('a, b and c');
  });

  it('names modules the way a sentence does', () => {
    expect(modulesPhrase(['Module 4'])).toBe('Module 4');
    expect(modulesPhrase(['Module 2', 'Module 3a'])).toBe('Modules 2 and 3a');
    expect(modulesPhrase(['Module 2', 'Module 3a', 'Module 4'])).toBe('Modules 2, 3a and 4');
  });

  it('names a project once per route', () => {
    for (const route of adoptionRoutes) {
      const named = [route.start.projectId, route.practice.projectId, ...route.beside.map((entry) => entry.projectId)];
      expect(new Set(named).size, route.id).toBe(named.length);
    }
  });

  it('backs the note on whose reading the routes are', () => {
    expect(routesNote).toMatch(/this site's reading/);
    expect(routesNoteSources.length).toBeGreaterThan(0);
    for (const [index, source] of routesNoteSources.entries()) expectQuoted(source, `routesNoteSources ${index + 1}`);
  });
});

describe('the routes a project serves', () => {
  it('are the routes that name it, with its role on each', () => {
    const served = (projectId: ProjectId) => routesServedBy(projectId).map(({ route, role }) => `${route.number} ${role}`);
    expect(served('workshop')).toEqual(['1 practice', '2 practice', '3 practice']);
    expect(served('self-service')).toEqual(['2 start']);
    expect(served('mcp-gateway')).toEqual(['1 start', '2 beside', '3 beside']);
    expect(served('blueprint')).toEqual(['3 start']);
  });

  it('gives every project at least one route', () => {
    for (const project of projects) {
      const served = routesServedBy(project.id);
      expect(served.length, project.id).toBeGreaterThan(0);
      for (const { route, role } of served) expect(roleOnRoute(route, project.id)).toBe(role);
    }
  });

  it('keeps the Home fact "On any route" true: every route names the MCP Gateway', () => {
    expect(storyChapters.govern.facts.map((fact) => fact.label)).toContain('On any route');
    expect(routesServedBy('mcp-gateway').map(({ route }) => route.id)).toEqual(adoptionRoutes.map((route) => route.id));
  });

  it('lists the other projects on those routes, never the project itself', () => {
    for (const project of projects) {
      const servedIds = routesServedBy(project.id).map(({ route }) => route.id);
      const neighbours = routeNeighbours(project.id);
      expect(neighbours.length, project.id).toBeGreaterThan(0);
      for (const neighbour of neighbours) {
        expect(neighbour.projectId, project.id).not.toBe(project.id);
        expect(servedIds, project.id).toContain(neighbour.route.id);
        expect(roleOnRoute(neighbour.route, neighbour.projectId)).toBe(neighbour.role);
      }
    }
  });
});

describe('framing', () => {
  it.each(FRAMING)('%s carries no number', (_where, text) => {
    expect(text.trim()).not.toBe('');
    expect(text).not.toMatch(/\d/);
  });

  it.each(adoptionRoutes.map((route) => [route.id, route.fits] as const))('%s: says when it fits without naming a project', (_id, fits) => {
    for (const project of projects) {
      expect(fits).not.toContain(project.shortName);
      expect(fits).not.toContain(project.name);
    }
  });
});
