// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { describe, expect, it } from 'vitest';
import type { GoldenPath, GoldenPathCatalog } from '../../api/client';
import formSrc from '../../actions/RegistrationForm.tsx?raw';
import intakePageSrc from '../../onboarding/Onboarding.tsx?raw';
import pageSrc from './GoldenPaths.tsx?raw';
import {
  DECLARED_BASIS_NOTE,
  NO_END_OF_SUPPORT,
  OTHER_CHOICE,
  OTHER_CLASSES_KEY,
  SUPPORT_CLASSES,
  UNKNOWN_BASIS_NOTE,
  UNKNOWN_SUPPORT,
  adoptionView,
  basisNote,
  catalogDay,
  defaultVersion,
  endOfSupportText,
  findPath,
  formatPct,
  goldenPathAttentionChip,
  goldenPathChoice,
  goldenPathLine,
  isReleased,
  isSelectableVersion,
  latestVersion,
  notYetReleasedChip,
  releasedText,
  supportClassChip,
  unselectableReason,
  versionChip,
  versionOptions,
  versionStatusChip,
} from './goldenPathView';

/** The day the fixtures are read on. */
const TODAY = '2026-11-29';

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

  it('accounts for agents in a class this build does not know, in one row worded as not known', () => {
    // What an API could send if it gave agents on an announced version a class of their own.
    const view = adoptionView({
      agents_total: 6,
      by_class: { supported: 2, deprecated: 1, unsupported: 0, not_in_catalog: 0, not_declared: 1, announced: 2 },
      on_supported_version: 3,
      share_of_all_pct: 50,
      share_of_declared_pct: 60,
    })!;
    expect(view.classes.map((c) => [c.label, c.count])).toEqual([
      ['Supported version', 2],
      ['Deprecated version', 1],
      ['Unsupported version', 0],
      ['Not in the catalog', 0],
      ['No golden path declared', 1],
      ['Support not known', 2],
    ]);
    expect(view.classes[5].key).toBe(OTHER_CLASSES_KEY);
    expect(view.classes.reduce((n, c) => n + c.count, 0)).toBe(6);
    // Such agents are not counted as on a supported version: the figure is the API's.
    expect(view.tiles[0].basis).toContain('3 of 6 agents');
    // The twin: with the five classes only, there is no sixth row, also when an unknown class holds nobody.
    const plain = adoptionView({ agents_total: 3, by_class: { supported: 3, announced: 0 } })!;
    expect(plain.classes.map((c) => c.key)).toEqual([...SUPPORT_CLASSES]);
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
    expect(task.versions.map((v) => isSelectableVersion(v, TODAY))).toEqual([false, true, true]);
    expect(defaultVersion(task, TODAY)).toBe('1.1.0');
    expect(defaultVersion(findPath(CATALOG, 'agenticai-chatbot-agent'), TODAY)).toBe('1.0.0');
    expect(defaultVersion(null, TODAY)).toBe('');
    expect(defaultVersion({ name: 'x', versions: [{ version: '1.0.0', status: 'unsupported' }] }, TODAY)).toBe('');
  });

  it('labels a version with its status', () => {
    const task = findPath(CATALOG, 'agenticai-task-agent')!;
    expect(versionOptions(task, TODAY).map((o) => o.label)).toEqual(['0.9.0 (unsupported)', '1.0.0 (deprecated)', '1.1.0 (supported, latest)']);
    expect(versionOptions(task, TODAY).map((o) => [o.version, o.selectable, o.latest])).toEqual([
      ['0.9.0', false, false],
      ['1.0.0', true, false],
      ['1.1.0', true, true],
    ]);
    expect(versionOptions(null, TODAY)).toEqual([]);
  });

  it('finds a path by its exact name only', () => {
    expect(findPath(CATALOG, 'agenticai-task-agent')?.title).toBe('Task agent');
    expect(findPath(CATALOG, 'Agenticai-Task-Agent')).toBeNull();
    expect(findPath(null, 'agenticai-task-agent')).toBeNull();
  });
});

describe('a version whose release date is ahead', () => {
  // The catalog lists 1.1.0 and announces 2.0.0 for a later day.
  const versions = (announced: Partial<GoldenPath['versions'][number]>): GoldenPath['versions'] => [
    { version: '1.0.0', released: '2026-03-01', status: 'deprecated', supported_until: '2027-06-30', days_left: 213 },
    { version: '1.1.0', released: '2026-09-01', status: 'supported', supported_until: null },
    { version: '2.0.0', released: '2027-03-01', status: 'supported', supported_until: null, ...announced },
  ];
  // What an API that does not look at the release date sends: the announced version is "supported" and "latest".
  const asSentBefore: GoldenPath = { name: 'agenticai-task-agent', versions: versions({ latest: true }) };
  // What an API that leaves it out of "latest" sends: the flag is on the version released last.
  const asSentNow: GoldenPath = {
    name: 'agenticai-task-agent',
    versions: versions({}).map((v) => (v.version === '1.1.0' ? { ...v, latest: true } : v)),
  };
  // And an API that gives it a status word of its own, which this build does not know.
  const withOwnStatus: GoldenPath = {
    name: 'agenticai-task-agent',
    versions: versions({ status: 'announced' }).map((v) => (v.version === '1.1.0' ? { ...v, latest: true } : v)),
  };

  it('tells a version that is announced from one that is released, the release day included', () => {
    expect(isReleased({ released: '2027-03-01' }, TODAY)).toBe(false);
    expect(isReleased({ released: '2026-11-30' }, TODAY)).toBe(false);
    expect(isReleased({ released: '2026-11-29' }, TODAY)).toBe(true);
    expect(isReleased({ released: '2026-09-01' }, TODAY)).toBe(true);
    // On its day it is released.
    expect(isReleased({ released: '2027-03-01' }, '2027-03-01')).toBe(true);
    // Nothing says that a version without a readable date is ahead.
    for (const released of [undefined, null, '', 'soon', '2027']) expect(isReleased({ released }, TODAY)).toBe(true);
  });

  it.each([
    ['an API that calls it supported and latest', asSentBefore],
    ['an API that leaves it out of latest', asSentNow],
    ['an API that gives it a status of its own', withOwnStatus],
  ])('is not offered first, cannot be chosen for a new agent and is not the latest, against %s', (_name, path) => {
    expect(defaultVersion(path, TODAY)).toBe('1.1.0');
    expect(latestVersion(path, TODAY)).toBe('1.1.0');
    const options = versionOptions(path, TODAY);
    expect(options.map((o) => [o.version, o.selectable, o.latest])).toEqual([
      ['1.0.0', true, false],
      ['1.1.0', true, true],
      ['2.0.0', false, false],
    ]);
    expect(options.map((o) => o.label)).toEqual(['1.0.0 (deprecated)', '1.1.0 (supported, latest)', '2.0.0 (not yet released)']);
    expect(options[2].chip.label).toBe('Not yet released');
    expect(options[2].chip.hint).toContain('2027-03-01');
    expect(unselectableReason(path.versions[2], TODAY)).toBe('This version is not released yet. Choose a released version.');
  });

  it('is offered, and is the latest, from its release day on', () => {
    for (const path of [asSentBefore, { ...asSentNow, versions: asSentNow.versions.map((v) => ({ ...v, latest: v.version === '2.0.0' })) }]) {
      expect(defaultVersion(path, '2027-03-01')).toBe('2.0.0');
      expect(latestVersion(path, '2027-03-01')).toBe('2.0.0');
      expect(versionOptions(path, '2027-03-01')[2]).toMatchObject({ label: '2.0.0 (supported, latest)', selectable: true, latest: true });
      expect(unselectableReason(path.versions[2], '2027-03-01')).toBeNull();
    }
  });

  it('starts from the released version that was released last when the flagged one cannot be chosen', () => {
    // The order in the catalog does not decide: the newest released one is listed first here.
    const shuffled: GoldenPath = { name: 'x', versions: [asSentBefore.versions[1], asSentBefore.versions[0], asSentBefore.versions[2]] };
    expect(defaultVersion(shuffled, TODAY)).toBe('1.1.0');
    expect(latestVersion(shuffled, TODAY)).toBe('1.1.0');
    // Of two released on the same day, the one listed later, as the API decides it.
    const sameDay: GoldenPath = {
      name: 'x',
      versions: [
        { version: '1.1.0', released: '2026-09-01', status: 'supported' },
        { version: '1.1.1', released: '2026-09-01', status: 'supported' },
        { version: '2.0.0', released: '2027-03-01', status: 'supported', latest: true },
      ],
    };
    expect(defaultVersion(sameDay, TODAY)).toBe('1.1.1');
    // Only announced versions: nothing is offered first, and nothing is called the latest.
    const onlyAhead: GoldenPath = { name: 'x', versions: [{ version: '2.0.0', released: '2027-03-01', status: 'supported', latest: true }] };
    expect(defaultVersion(onlyAhead, TODAY)).toBe('');
    expect(latestVersion(onlyAhead, TODAY)).toBeNull();
  });

  it('calls no version the latest when the API flags none, as before', () => {
    const unflagged: GoldenPath = { name: 'x', versions: versions({}) };
    expect(latestVersion(unflagged, TODAY)).toBeNull();
    expect(versionOptions(unflagged, TODAY).some((o) => o.latest)).toBe(false);
    // A form still starts from the newest version a new agent may take.
    expect(defaultVersion(unflagged, TODAY)).toBe('1.1.0');
  });

  it('still refuses an unsupported version for its own reason', () => {
    expect(unselectableReason({ status: 'unsupported', released: '2025-01-01' }, TODAY)).toBe('This version is no longer supported. Choose a supported version.');
    expect(unselectableReason({ status: 'deprecated', released: '2026-03-01' }, TODAY)).toBeNull();
    expect(unselectableReason({ status: 'supported' }, TODAY)).toBeNull();
  });

  it('shows the status of a released version and "Not yet released" for one that is ahead, whatever status it was sent with', () => {
    expect(versionChip({ status: 'supported', released: '2026-09-01' }, TODAY)).toBe(versionStatusChip('supported'));
    expect(versionChip({ status: 'supported', released: '2027-03-01' }, TODAY).label).toBe('Not yet released');
    expect(versionChip({ status: 'announced', released: '2027-03-01' }, TODAY).label).toBe('Not yet released');
    // A word this build does not know, on a released version, is still "not known" and never "supported".
    expect(versionChip({ status: 'announced', released: '2026-09-01' }, TODAY)).toBe(UNKNOWN_SUPPORT);
    expect(notYetReleasedChip('2027-03-01').cls).not.toBe(versionStatusChip('supported').cls);
    expect(notYetReleasedChip(null).hint).toBe('The catalog announces this version. A new agent cannot start from it before then.');
  });

  it('says in the Released column that the date is ahead', () => {
    expect(releasedText({ released: '2026-09-01' }, TODAY)).toBe('2026-09-01');
    expect(releasedText({ released: '2027-03-01' }, TODAY)).toBe('Announced for 2027-03-01');
    expect(releasedText({ released: null }, TODAY)).toBe('Not published');
    expect(releasedText({}, TODAY)).toBe('Not published');
  });

  it('reads the day from the API’s answer, so that a wrong clock in the browser changes nothing', () => {
    const wrongClock = new Date('2031-01-01T00:00:00Z');
    expect(catalogDay({ generated_at: '2026-11-29T10:15:00Z' }, wrongClock)).toBe('2026-11-29');
    expect(catalogDay({ generated_at: ' 2026-11-29T23:59:59Z ' }, wrongClock)).toBe('2026-11-29');
    // Without a readable time in the answer, the clock's day in UTC.
    for (const generated_at of [undefined, null, '', 'yesterday']) {
      expect(catalogDay({ generated_at }, new Date('2026-11-29T23:59:59Z'))).toBe('2026-11-29');
    }
    expect(catalogDay(null, new Date('2026-11-30T00:00:01Z'))).toBe('2026-11-30');
    expect(catalogDay(undefined)).toMatch(/^\d{4}-\d{2}-\d{2}$/);
  });

  it('is used by the page and by both forms on the day the catalog speaks of', () => {
    expect(pageSrc).toContain('<PathCard key={path.name} path={path} today={catalogDay(data)} />');
    expect(pageSrc).toContain('const options = versionOptions(path, today);');
    expect(pageSrc).toContain('{latest && <span className="ml-2 font-sans text-slate-600">Latest</span>}');
    expect(pageSrc).toContain('{releasedText(version, today)}');
    expect(pageSrc).not.toContain('version.latest');
    // The registration form lists every version and offers a released one first.
    expect(formSrc).toContain('const today = catalogDay(catalog);');
    expect(formSrc).toContain("set('goldenPathVersion', defaultVersion(findPath(catalog, value), today));");
    expect(formSrc).toContain('{versionOptions(path, today).map((v) => (');
    // The intake does the same, and does not let an announced version be chosen.
    expect(intakePageSrc).toContain('goldenPathVersion: defaultVersion(findPath(catalog, e.target.value), catalogDay(catalog))');
    expect(intakePageSrc).toContain('<option key={v.version} value={v.version} disabled={!v.selectable}>{v.label}</option>');
    expect(intakePageSrc).toContain('A version whose support has ended, or that is not released yet, cannot be chosen.');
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
