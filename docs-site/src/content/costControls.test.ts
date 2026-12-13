/**
 * Invariants of the two additions to the Costs and cleanup page.
 *
 * `facts.test.ts` reads every source pointer of `costControls.ts` against the repository. This file
 * holds what is particular to the module: that the two lists are the README's own lists, item for
 * item and in its order, that the controls are the cells of the Cost row and nothing else, and that
 * the text states no price.
 */
import { readFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';

import {
  billedCostLimitation,
  billedCostNote,
  COST_CAPABILITY_ID,
  costControls,
  costControlsLead,
  costControlsTitle,
  costDrivers,
  costLayers,
  costLayersLead,
  costLayersTitle,
  teardownDocumented,
  teardownNoteTitle,
} from './costControls';
import { capabilities, projects } from './data';
import { facts } from './facts';
import { limitations } from './limitations';
import { capabilityMatrix } from './matrix';

const REPO_ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..', '..');
const README = readFileSync(join(REPO_ROOT, 'enterprise-agentic-ai-platform-blueprint/README.md'), 'utf8').split(/\r?\n/);

/** The items of the README line that opens with the layer's name in bold: what follows the dash, split at the commas. */
function readmeItems(name: string): string[] {
  const line = README.find((entry) => entry.includes(`**${name}**`));
  if (!line) throw new Error(`The README has no line for "${name}"`);
  const list = line.slice(line.indexOf(`**${name}**`) + name.length + 4).replace(/^\s*\S\s+/, '');
  return list
    .replace(/\.\s*$/, '')
    .split(/,\s+/)
    .map((item) => item.replace(/^and\s+/, ''));
}

describe('where cost sits', () => {
  it('lists the two layers of the README, item for item and in its order', () => {
    expect(costLayers.map((layer) => layer.id)).toEqual(['shared', 'workstream']);
    for (const layer of costLayers) {
      const inReadme = readmeItems(layer.name);
      expect(inReadme.length, layer.name).toBeGreaterThan(1);
      expect(layer.items.map((item) => item.toLowerCase()), layer.name).toEqual(inReadme.map((item) => item.toLowerCase()));
      // Only the first letter differs from the README's spelling.
      layer.items.forEach((item, index) => expect(item.slice(1), layer.name).toBe(inReadme[index].slice(1)));
    }
  });

  it('says that the Blueprint documents no figure only while that is so', () => {
    expect(costLayersLead).toMatch(/the Blueprint documents no figure\.$/);
    expect(facts.blueprint.cost.notDocumented).toBe(true);
  });

  it('states no price and no saving', () => {
    const texts = [
      costLayersTitle,
      costLayersLead,
      costDrivers.text,
      costControlsTitle,
      costControlsLead,
      teardownNoteTitle,
      billedCostNote.title,
      billedCostNote.text,
      billedCostNote.condition,
      ...costLayers.flatMap((layer) => [layer.name, layer.carriedFor, ...layer.items]),
    ];
    for (const text of texts) {
      expect(text, text).not.toMatch(/\d/);
      expect(text, text).not.toMatch(/[$€£%]|\b(?:sav(?:e|es|ing|ings)|cheaper|cut costs?)\b/i);
    }
  });
});

describe('cost controls', () => {
  it('are the cells of the Cost row of the capability matrix, one for each project', () => {
    expect(capabilities.some((capability) => capability.id === COST_CAPABILITY_ID)).toBe(true);
    const row = capabilityMatrix.find((entry) => entry.capabilityId === COST_CAPABILITY_ID);
    expect(row).toBeDefined();
    const controls = costControls();
    expect(controls.map((control) => control.projectId)).toEqual(projects.map((project) => project.id));
    for (const control of controls) expect(control.cell, control.projectId).toBe(row?.cells[control.projectId]);
  });

  it('bounds the billed cost view with a limitation of the Blueprint that says what is not validated', () => {
    const limitation = billedCostLimitation();
    expect(limitations.blueprint).toContain(limitation);
    expect(limitation.title).toBeTruthy();
    expect(limitation.text).toMatch(/an allocation by tag/);
    expect(billedCostNote.sources.length).toBeGreaterThan(0);
    for (const source of billedCostNote.sources) expect(source.quote).toBeTruthy();
    expect(billedCostNote.condition).toMatch(/optional portal/);
  });

  it('names for teardown the projects whose fact is documented', () => {
    const documented = teardownDocumented();
    expect(documented.length).toBeGreaterThan(0);
    for (const id of documented) {
      expect(facts[id].teardown.notDocumented).not.toBe(true);
      expect(facts[id].teardown.source).toBeDefined();
    }
    for (const project of projects) {
      if (documented.includes(project.id)) continue;
      const fact = facts[project.id].teardown;
      expect(fact.notDocumented === true || fact.source === undefined, project.id).toBe(true);
    }
  });
});
