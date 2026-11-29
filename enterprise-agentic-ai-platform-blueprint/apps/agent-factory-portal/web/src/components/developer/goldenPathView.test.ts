// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { describe, expect, it } from 'vitest';
import type { GoldenPathCatalog } from '../../api/client';
import pageSrc from './GoldenPaths.tsx?raw';
import {
  DECLARED_BASIS_NOTE,
  NO_END_OF_SUPPORT,
  OTHER_CHOICE,
  SUPPORT_CLASSES,
  UNKNOWN_BASIS_NOTE,
  UNKNOWN_SUPPORT,
  adoptionView,
  basisNote,
  defaultVersion,
  endOfSupportText,
  findPath,
  formatPct,
  goldenPathAttentionChip,
  goldenPathChoice,
  goldenPathLine,
  isSelectableVersion,
  supportClassChip,
  versionOptionLabel,
  versionStatusChip,
} from './goldenPathView';

const CATALOG: GoldenPathCatalog = {
  paths: [
    {
      name: 'agenticai-task-agent',
      title: 'Task agent',
      framework: 'strands',
      kind: 'task',
      versions: [
        { version: '0.9.0', status: 'unsupported', supported_until: '2026-01-31' },
        { version: '1.0.0', status: 'deprecated', supported_until: '2027-06-30', days_left: 213 },
        { version: '1.1.0', status: 'supported', supported_until: null, latest: true },
      ],
    },
    { name: 'agenticai-chatbot-agent', kind: 'chatbot', versions: [{ version: '1.0.0', status: 'supported' }] },
  ],
};

describe('versionStatusChip', () => {
  it('words the three statuses', () => {
    expect(versionStatusChip('supported').label).toBe('Supported');
    expect(versionStatusChip('deprecated').label).toBe('Deprecated');
    expect(versionStatusChip('UNSUPPORTED').label).toBe('Unsupported');
  });

  it('shows a status it does not know, or none, as not known and never as supported', () => {
    for (const raw of ['retired', '', null, undefined]) {
      expect(versionStatusChip(raw)).toBe(UNKNOWN_SUPPORT);
    }
    expect(UNKNOWN_SUPPORT.label).toBe('Support not known');
  });
});

describe('supportClassChip', () => {
  it('words every class the API sends', () => {
    expect(SUPPORT_CLASSES.map((c) => supportClassChip(c)?.label)).toEqual([
      'Supported version',
      'Deprecated version',
      'Unsupported version',
      'Not in the catalog',
      'No golden path declared',
    ]);
  });

  it('shows nothing when the API sent no class, and "not known" for a class it does not know', () => {
    expect(supportClassChip(undefined)).toBeNull();
    expect(supportClassChip(null)).toBeNull();
    expect(supportClassChip('')).toBeNull();
    expect(supportClassChip('experimental')).toBe(UNKNOWN_SUPPORT);
  });
});

describe('endOfSupportText', () => {
  it('says in words that no end of support is published, and never invents a date', () => {
    expect(endOfSupportText({ supported_until: null, status: 'supported' })).toBe(NO_END_OF_SUPPORT);
    expect(endOfSupportText({ status: 'supported' })).toBe('No end of support published');
    expect(endOfSupportText({ supported_until: '  ', status: 'deprecated' })).toBe(NO_END_OF_SUPPORT);
  });

  it('gives the date, with the days left when the API counted them', () => {
    expect(endOfSupportText({ supported_until: '2027-06-30', status: 'supported', days_left: 213 })).toBe('Supported until 2027-06-30 (213 days left)');
    expect(endOfSupportText({ supported_until: '2027-06-30', status: 'supported', days_left: 1 })).toBe('Supported until 2027-06-30 (1 day left)');
    expect(endOfSupportText({ supported_until: '2027-06-30', status: 'deprecated', days_left: null })).toBe('Supported until 2027-06-30');
  });

  it('says that support ended for an unsupported version', () => {
    expect(endOfSupportText({ supported_until: '2026-01-31', status: 'unsupported', days_left: -300 })).toBe('Support ended on 2026-01-31');
  });
});

describe('adoptionView', () => {
  it('gives both percentages with their denominators in words', () => {
    const view = adoptionView({
      agents_total: 10,
      by_class: { supported: 3, deprecated: 1, unsupported: 1, not_in_catalog: 1, not_declared: 4 },
      on_supported_version: 4,
      share_of_all_pct: 40,
      share_of_declared_pct: 66.666,
    })!;
    expect(view.tiles[0]).toEqual({
      heading: 'On a supported version, of all agents',
      figure: '40%',
      basis: '4 of 10 agents in the inventory. Deprecated versions count as supported.',
    });
    expect(view.tiles[1].figure).toBe('66.7%');
    expect(view.tiles[1].basis).toBe('4 of 6 agents whose registration declares a golden path.');
    expect(view.classes.map((c) => c.count)).toEqual([3, 1, 1, 1, 4]);
  });

  it('never shows 0% for an empty inventory or when nobody declares a golden path', () => {
    const empty = adoptionView({ agents_total: 0, by_class: {}, share_of_all_pct: null, share_of_declared_pct: null })!;
    expect(empty.tiles.map((t) => t.figure)).toEqual(['No agents', 'None declared']);
    const undeclared = adoptionView({ agents_total: 3, by_class: { not_declared: 3 }, on_supported_version: 0, share_of_all_pct: 0, share_of_declared_pct: null })!;
    // Twin: with agents and none on a supported version, 0% is the honest figure of the first tile.
    expect(undeclared.tiles[0].figure).toBe('0%');
    expect(undeclared.tiles[1].figure).toBe('None declared');
    expect(undeclared.tiles[1].basis).toContain('nothing to take a share of');
  });

  it('says "Not available" when there are agents and the API sent no percentage', () => {
    const view = adoptionView({ agents_total: 5, by_class: { supported: 5 } })!;
    expect(view.tiles.map((t) => t.figure)).toEqual(['Not available', 'Not available']);
    expect(view.tiles[0].basis).toContain('5 of 5 agents');
  });

  it('is null when the catalog carries no adoption', () => {
    expect(adoptionView(null)).toBeNull();
    expect(adoptionView(undefined)).toBeNull();
  });

  it('states the basis of the counts', () => {
    expect(DECLARED_BASIS_NOTE).toContain('declares');
    expect(DECLARED_BASIS_NOTE).toContain('not verified against the image that is deployed');
    expect(basisNote('declared')).toBe(DECLARED_BASIS_NOTE);
    expect(basisNote(undefined)).toBe(DECLARED_BASIS_NOTE);
    expect(pageSrc).toContain('{basisNote(catalog.basis)}');
  });

  it('does not explain a basis it does not know as "declared"', () => {
    expect(basisNote('verified')).toBe(UNKNOWN_BASIS_NOTE);
    expect(UNKNOWN_BASIS_NOTE).not.toContain('declares');
  });
});

describe('formatPct', () => {
  it('rounds to one decimal and refuses what is not a number', () => {
    expect(formatPct(33.333)).toBe('33.3%');
    expect(formatPct(100)).toBe('100%');
    expect(formatPct(0)).toBe('0%');
    expect(formatPct(null)).toBeNull();
    expect(formatPct(undefined)).toBeNull();
    expect(formatPct(Number.NaN)).toBeNull();
  });
});

describe('versions a form offers', () => {
  it('offers every version that is not unsupported, and starts from the latest of them', () => {
    const task = findPath(CATALOG, 'agenticai-task-agent')!;
    expect(task.versions.map(isSelectableVersion)).toEqual([false, true, true]);
    expect(defaultVersion(task)).toBe('1.1.0');
    expect(defaultVersion(findPath(CATALOG, 'agenticai-chatbot-agent'))).toBe('1.0.0');
    expect(defaultVersion(null)).toBe('');
    expect(defaultVersion({ name: 'x', versions: [{ version: '1.0.0', status: 'unsupported' }] })).toBe('');
  });

  it('labels a version with its status', () => {
    const task = findPath(CATALOG, 'agenticai-task-agent')!;
    expect(task.versions.map(versionOptionLabel)).toEqual(['0.9.0 (unsupported)', '1.0.0 (deprecated)', '1.1.0 (supported, latest)']);
  });

  it('finds a path by its exact name only', () => {
    expect(findPath(CATALOG, 'agenticai-task-agent')?.title).toBe('Task agent');
    expect(findPath(CATALOG, 'Agenticai-Task-Agent')).toBeNull();
    expect(findPath(null, 'agenticai-task-agent')).toBeNull();
  });
});

describe('goldenPathChoice', () => {
  it('maps a listed path and version onto the two selects', () => {
    expect(goldenPathChoice('agenticai-task-agent', '1.1.0', CATALOG)).toEqual({ path: 'catalog', version: 'catalog' });
    // An unsupported version is still a listed one: an existing record stays as it is.
    expect(goldenPathChoice('agenticai-task-agent', '0.9.0', CATALOG)).toEqual({ path: 'catalog', version: 'catalog' });
  });

  it('keeps a value the catalog does not list as Other, so the record stays editable', () => {
    expect(goldenPathChoice('in-house-template', '3.2.0', CATALOG)).toEqual({ path: 'other', version: 'other' });
    expect(goldenPathChoice('agenticai-task-agent', '7.0.0', CATALOG)).toEqual({ path: 'catalog', version: 'other' });
    expect(goldenPathChoice('', '1.0.0', CATALOG)).toEqual({ path: 'other', version: 'other' });
  });

  it('is "none" for a record that declares nothing', () => {
    expect(goldenPathChoice('', '', CATALOG)).toEqual({ path: 'none', version: 'catalog' });
    expect(goldenPathChoice('  ', ' ', null)).toEqual({ path: 'none', version: 'catalog' });
  });

  it('uses a value for Other that cannot be a golden-path name', () => {
    expect(findPath(CATALOG, OTHER_CHOICE)).toBeNull();
    expect(OTHER_CHOICE).toMatch(/^__/);
  });
});

describe('an agent’s golden path', () => {
  it('flags only a deprecated or unsupported version in the agents list', () => {
    expect(goldenPathAttentionChip('unsupported')?.label).toBe('Unsupported golden path');
    expect(goldenPathAttentionChip('deprecated')?.label).toBe('Deprecated golden path');
    for (const quiet of ['supported', 'not_in_catalog', 'not_declared', 'something', '', null, undefined]) {
      expect(goldenPathAttentionChip(quiet)).toBeNull();
    }
  });

  it('shows the declared name and version with the support chip on the agent’s page', () => {
    expect(goldenPathLine({ governance: { golden_path: { name: 'agenticai-task-agent', version: '1.0.0' } }, golden_path_support: 'supported' })).toEqual({
      declared: 'agenticai-task-agent 1.0.0',
      chip: supportClassChip('supported'),
    });
    expect(goldenPathLine({ governance: null, golden_path_support: 'not_declared' })).toEqual({ declared: null, chip: supportClassChip('not_declared') });
  });

  it('shows the declared value without a chip on an API that sends no class, and nothing when nothing is declared', () => {
    expect(goldenPathLine({ governance: { golden_path: { name: 'agenticai-task-agent', version: '1.0.0' } } })).toEqual({
      declared: 'agenticai-task-agent 1.0.0',
      chip: null,
    });
    expect(goldenPathLine({ governance: { golden_path: null } })).toBeNull();
    expect(goldenPathLine({})).toBeNull();
  });
});

describe('the page against an API without the catalog', () => {
  it('says that the catalog is not available instead of showing an error or an empty catalog', () => {
    expect(pageSrc).toContain(') : isNotFound(cause) ? (');
    expect(pageSrc.indexOf('isNotFound(cause)')).toBeLessThan(pageSrc.indexOf('error || !data'));
    expect(pageSrc).toContain('The golden-path catalog is not available here');
  });
});
