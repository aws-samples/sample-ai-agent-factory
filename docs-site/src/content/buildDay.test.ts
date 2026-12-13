/**
 * Invariants of the build day.
 *
 * `facts.test.ts` reads every source pointer of `buildDay.ts` against the repository. This file
 * holds what is particular to the module: that the agenda is the Workshop's longest track and
 * cannot drift from it, that Module 5 is what the Workshop's guide says it is, that each duration
 * is the one its document prints, and that the list for the day is made of facts the site already
 * has and of nothing else.
 */
import { readFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';

import {
  BUILD_DAY_TRACK_NUMBER,
  buildDayAgenda,
  buildDayDurations,
  buildDayLead,
  buildDayShorter,
  buildDayTitle,
  buildDayTrack,
  closingStep,
  dayChecks,
  dayChecksNote,
  moduleFive,
  moduleOneTime,
} from './buildDay';
import { facts } from './facts';
import { workshopModules } from './projects/workshop-modules';
import { workshopTracks } from './tracks';
import { BUILD_DAY_ID, BUILD_DAY_PATH, PATHS, SELF_CHECK_PATH } from '../paths';

const REPO_ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..', '..');

function repoFile(file: string): string {
  return readFileSync(join(REPO_ROOT, file), 'utf8');
}

/** "Modules 1 → 2 → 3a" as ['Module 1', 'Module 2', 'Module 3a']. */
function modulesOfRow(row: string): string[] {
  const list = /Modules ([\w →]+?) end-to-end/.exec(row)?.[1] ?? '';
  return list.split(' → ').map((number) => `Module ${number}`);
}

/** Every number in a text, as written. */
function numbers(text: string): string[] {
  return text.match(/\d+(?:\.\d+)?/g) ?? [];
}

const agenda = buildDayAgenda();
const modules = agenda.filter((item) => item.kind === 'module');

describe('the build day agenda', () => {
  it('follows the longest track of the Workshop, module for module', () => {
    const track = buildDayTrack();
    expect(track.number).toBe(BUILD_DAY_TRACK_NUMBER);
    const longest = [...workshopTracks].sort((a, b) => b.modules.length - a.modules.length)[0];
    expect(track.number, 'the day follows the track with the most modules').toBe(longest.number);
    // Module 5 is the guide's; everything in front of it is the track, in the track's order.
    expect(modules.slice(0, -1).map((item) => item.name)).toEqual(track.modules);
    expect(modules[modules.length - 1].name).toBe(moduleFive.name);
  });

  it('says of each module of the track what the Workshop page says, with the same source', () => {
    for (const item of modules.slice(0, -1)) {
      const module = workshopModules.find((entry) => entry.name === item.name);
      expect(module, item.name).toBeDefined();
      expect(item.id).toBe(module?.id);
      expect(item.title).toBe(module?.title);
      expect(item.summary).toBe(module?.summary);
      expect(item.source).toBe(module?.source);
    }
  });

  it('lists the modules the guide lists for that track, in the same order', () => {
    const row = buildDayDurations.guide.source.quote;
    expect(modulesOfRow(row)).toEqual(modules.map((item) => item.name));
    // The README's row is the same track without Module 5.
    expect(modulesOfRow(buildDayDurations.readme.source.quote)).toEqual(buildDayTrack().modules);
  });

  it('gives Module 5 the title and the line the Workshop gives it', () => {
    const page = repoFile(moduleFive.page[0].file);
    expect(page).toContain(`title: "${moduleFive.name}: ${moduleFive.title}"`);
    // The summary is the guide's bullet, with a capital and a full stop.
    const sentence = moduleFive.summary.replace(/\.$/, '');
    const inGuide = sentence.charAt(0).toLowerCase() + sentence.slice(1);
    expect(repoFile(moduleFive.source.file)).toContain(`**${moduleFive.name}: ${moduleFive.title}**`);
    expect(repoFile(moduleFive.source.file)).toContain(inGuide);
    expect(inGuide.startsWith(moduleFive.source.quote)).toBe(true);
    // The module's page says that it is for every track, so it belongs to the track of the day.
    expect(moduleFive.page[1].quote).toMatch(/^\*\*All tracks\*\*/);
  });

  it('ends with a step of this site that has no source and leads to the self-check and the routes', () => {
    const last = agenda[agenda.length - 1];
    expect(last).toBe(closingStep);
    expect(agenda.filter((item) => item.kind === 'close')).toHaveLength(1);
    expect(last.source).toBeUndefined();
    expect(last.links?.map((link) => link.to)).toEqual([SELF_CHECK_PATH, `${PATHS.whichProject}#by-route`]);
    for (const item of modules) expect(item.source?.quote, item.name).toBeTruthy();
  });

  it('has unique ids and gives a time only where the Workshop documents one', () => {
    const ids = agenda.map((item) => item.id);
    expect(new Set(ids).size).toBe(ids.length);
    const timed = agenda.filter((item) => item.time);
    expect(timed.map((item) => item.id)).toEqual(['module-1']);
    expect(timed[0].time).toBe(moduleOneTime);
    expect(numbers(moduleOneTime.value)).toEqual(numbers(moduleOneTime.source?.quote ?? ''));
    // No time of day anywhere: the hours of the day are for whoever runs it.
    for (const item of agenda) expect(`${item.title} ${item.summary}`, item.id).not.toMatch(/\d{1,2}:\d{2}/);
  });
});

describe('the two durations', () => {
  it('prints each figure as its document prints it', () => {
    const { guide, readme } = buildDayDurations;
    expect(numbers(guide.value)).toEqual(numbers(guide.source.quote.split('|')[1]));
    expect(numbers(readme.value)).toEqual(numbers(readme.source.quote.split('|')[1]));
    expect(guide.source.file).not.toBe(readme.source.file);
  });

  it('gives the README figure the site shows for that track elsewhere', () => {
    expect(buildDayDurations.readme.value).toBe(buildDayTrack().duration);
    expect(buildDayDurations.readme.source.file).toBe(buildDayTrack().source.file);
  });

  it('points at the shorter tracks without repeating a figure for them', () => {
    expect(buildDayShorter.text).not.toMatch(/\d/);
    expect(buildDayShorter.link.to).toBe('#tracks');
    // The count in the sentence is the count of the tracks that are not the day's.
    expect(workshopTracks.filter((track) => track.number !== BUILD_DAY_TRACK_NUMBER)).toHaveLength(2);
    expect(buildDayShorter.text).toMatch(/two shorter tracks/);
  });
});

describe('the list for whoever runs the day', () => {
  it('is made of facts of the Workshop that the site already shows, each with its source', () => {
    const workshop = facts.workshop;
    expect(dayChecks.map((check) => check.fact)).toEqual([
      workshop.accountTopology,
      workshop.regions,
      workshop.firstDeploy,
      workshop.cost,
      workshop.teardown,
    ]);
    for (const check of dayChecks) {
      expect(check.title.trim(), check.id).not.toBe('');
      expect(check.title, `${check.id} states a figure of its own`).not.toMatch(/\d/);
      expect(check.fact.source?.file ?? check.fact.source?.url, check.id).toBeTruthy();
      if (check.also) {
        expect(check.also.source.file, check.id).toBeTruthy();
        expect(check.also.source.quote, check.id).toBeTruthy();
      }
    }
    expect(new Set(dayChecks.map((check) => check.id)).size).toBe(dayChecks.length);
    expect(dayChecksNote).toMatch(/the Workshop's own statement/);
  });

  it('links only to parts of this site that belong to the Workshop', () => {
    const links = dayChecks.flatMap((check) => (check.link ? [check.link.to] : []));
    // The last one is a part of the Workshop page itself, where the section is.
    expect(links).toEqual([`${PATHS.prerequisites}#workshop`, `${PATHS.costsAndCleanup}#workshop`, '#teardown']);
  });
});

describe('the section', () => {
  it('says whose proposal the day is, and what is the Workshop\'s own', () => {
    expect(buildDayTitle).toBe('Run it as a build day');
    expect(buildDayLead).toMatch(/The day is this site's proposal\./);
    expect(buildDayLead).toMatch(/is the Workshop's own\.$/);
    expect(buildDayLead).not.toMatch(/\d/);
  });

  it('has its address on the Workshop page', () => {
    expect(BUILD_DAY_ID).toBe('build-day');
    expect(BUILD_DAY_PATH).toBe('/projects/workshop/#build-day');
  });
});
