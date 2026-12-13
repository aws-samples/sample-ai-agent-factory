/**
 * Invariants of the security controls read by line of defence.
 *
 * The module writes nothing about a project: every control is a cell of the security matrix and
 * every limitation is an entry of `limitations.ts`, and `facts.test.ts` already reads the sources
 * of both against the repository. This file holds what is particular to the grouping: that it
 * loses no cell and repeats none, that every limitation it names exists once, and that the counts
 * above the layers are counted and not written.
 */
import { describe, expect, it } from 'vitest';

import { projects } from './data';
import { limitations } from './limitations';
import { securityMatrix } from './matrix';
import {
  hasControl,
  layerTally,
  noLimitationNote,
  resolveLayers,
  securityLayers,
  securityLayersLead,
} from './securityLayers';

const layers = resolveLayers();

describe('security layers', () => {
  it('puts every row of the security matrix in exactly one layer', () => {
    const placed = securityLayers.flatMap((layer) => layer.controlIds);
    expect([...placed].sort()).toEqual(securityMatrix.map((row) => row.id).sort());
    expect(new Set(placed).size).toBe(placed.length);
    for (const layer of securityLayers) expect(layer.controlIds.length, layer.id).toBeGreaterThan(0);
  });

  it('has unique ids and numbers the layers from 1 in their order', () => {
    const ids = securityLayers.map((layer) => layer.id);
    expect(new Set(ids).size).toBe(ids.length);
    expect(layers.map((layer) => layer.number)).toEqual(ids.map((_, index) => index + 1));
  });

  it('keeps every cell of the matrix: with the control or without it, never both and never lost', () => {
    for (const layer of layers) {
      const cells = [...layer.controls, ...layer.notCovered];
      expect(cells).toHaveLength(layer.controlIds.length * projects.length);
      for (const entry of layer.controls) expect(hasControl(entry.cell), `${layer.id} ${entry.projectId}`).toBe(true);
      for (const entry of layer.notCovered) expect(hasControl(entry.cell), `${layer.id} ${entry.projectId}`).toBe(false);
      for (const entry of cells) {
        const row = securityMatrix.find((candidate) => candidate.id === entry.controlId);
        expect(entry.cell, `${layer.id} ${entry.controlId} ${entry.projectId}`).toBe(row?.cells[entry.projectId]);
        expect(entry.controlName).toBe(row?.name);
      }
    }
  });

  it('names only limitations that exist, each once, under the project that states it', () => {
    const named = securityLayers.flatMap((layer) => layer.limitationIds);
    expect(new Set(named).size, 'a limitation is listed in two layers').toBe(named.length);
    for (const layer of layers) {
      expect(layer.limitations.map((entry) => entry.limitation.id)).toEqual(layer.limitationIds);
      for (const entry of layer.limitations) {
        expect(limitations[entry.projectId], entry.limitation.id).toContain(entry.limitation);
        expect(entry.label).toBe(entry.limitation.title ?? entry.limitation.text);
        expect(entry.label.trim(), entry.limitation.id).not.toBe('');
        // A bare text is shown with the heading it is an item of, and as plain text: no markup to render.
        if (entry.limitation.title) expect(entry.context, entry.limitation.id).toBeUndefined();
        else {
          expect(entry.context, entry.limitation.id).toBe(entry.limitation.source.heading);
          expect(entry.context, entry.limitation.id).toBeTruthy();
        }
        expect(entry.label, entry.limitation.id).not.toMatch(/[`*_]/);
      }
    }
  });

  it('counts the tally from the matrix and from the lists', () => {
    const tally = layerTally();
    const cells = securityMatrix.flatMap((row) => projects.map((project) => row.cells[project.id]));
    const withControl = cells.filter((cell) => hasControl(cell));
    expect(tally.controls).toBe(withControl.length);
    expect(tally.notCovered).toBe(cells.length - withControl.length);
    expect(tally.controls + tally.notCovered).toBe(securityMatrix.length * projects.length);
    expect(tally.byPosture.reduce((sum, entry) => sum + entry.count, 0)).toBe(tally.controls);
    for (const entry of tally.byPosture) {
      expect(entry.count).toBe(withControl.filter((cell) => cell.posture === entry.posture).length);
      expect(entry.count).toBeGreaterThan(0);
    }
    expect(tally.limitations).toBe(securityLayers.reduce((sum, layer) => sum + layer.limitationIds.length, 0));
  });

  it('states nothing about a project in its own words and carries no number', () => {
    const framing = [
      securityLayersLead,
      noLimitationNote,
      ...securityLayers.flatMap((layer) => [layer.name, layer.question]),
    ];
    for (const text of framing) {
      expect(text, text).not.toMatch(/\d/);
      for (const project of projects) {
        expect(text, text).not.toContain(project.shortName);
        expect(text, text).not.toContain(project.name);
      }
    }
    for (const layer of securityLayers) expect(layer.question.endsWith('?'), layer.id).toBe(true);
  });
});
