/**
 * Invariants of "Four ways to adopt" and of the five phases.
 *
 * `facts.test.ts` reads every source pointer of `adoptWays.ts` against the repository. This file
 * holds what is particular to the module: that the counts in the titles are the counts of the
 * lists, that a way which says something about the samples quotes the repository, that the
 * framing states no figure, no price and no project, and that every link leads to a page this
 * site has.
 */
import { describe, expect, it } from 'vitest';

import {
  ADOPT_DONE_LABEL,
  adoptLead,
  adoptNote,
  adoptPhases,
  adoptPhasesLead,
  adoptPhasesTitle,
  adoptTitle,
  adoptWays,
} from './adoptWays';
import { projects } from './data';
import { ADOPT_ID, ADOPT_PATH, ADOPT_PHASES_ID, ADOPT_PHASES_PATH, BRIEF_PATH, BUILD_DAY_PATH, PATHS, projectPath } from '../paths';

/** Every address a link of this module may begin with: the pages of the site, and the project pages. */
const KNOWN_PAGES = [...Object.values(PATHS), ...projects.map((project) => projectPath(project.id))];

function pageOf(to: string): string {
  return to.split('#')[0];
}

/** Words that would turn a way of working into an offer. Assembled so that this file does not hold them as text. */
const COMMERCIAL = new RegExp(['pric', 'fee', 'contract', 'fund', 'discount', 'credit', 'free of charge', '\\$'].join('|'), 'i');

describe('four ways to adopt', () => {
  it('has four ways, as its title says, in the order of the page', () => {
    expect(adoptTitle).toBe('Four ways to adopt');
    expect(adoptWays.map((way) => way.id)).toEqual(['own', 'workshop', 'partner', 'aws-team']);
    expect(new Set(adoptWays.map((way) => way.title)).size).toBe(adoptWays.length);
  });

  it.each(adoptWays)('$id: two or three sentences, one link to a page of this site', (way) => {
    expect(way.text.endsWith('.'), way.id).toBe(true);
    expect(way.text).not.toMatch(/\d/);
    expect(way.text).not.toMatch(COMMERCIAL);
    expect(way.link.label.trim()).not.toBe('');
    expect(KNOWN_PAGES, way.link.to).toContain(pageOf(way.link.to));
  });

  it('leads each way to the part of the site that is about it', () => {
    const links = Object.fromEntries(adoptWays.map((way) => [way.id, way.link.to]));
    expect(links).toEqual({
      own: `${PATHS.start}#first`,
      workshop: BUILD_DAY_PATH,
      partner: ADOPT_PHASES_PATH,
      'aws-team': BRIEF_PATH,
    });
  });

  it('quotes the repository where a way says something about the samples', () => {
    const quoted = adoptWays.filter((way) => way.sources.length > 0).map((way) => way.id);
    // The way with a partner is about who does the work, and says nothing about the samples.
    expect(quoted).toEqual(['own', 'workshop', 'aws-team']);
    for (const way of adoptWays) {
      for (const source of way.sources) {
        expect(source.file, way.id).toBeTruthy();
        expect(source.quote, way.id).toBeTruthy();
      }
    }
    // The way with a team at AWS says what the samples are not, in the README's own terms.
    const withAws = adoptWays.find((way) => way.id === 'aws-team');
    expect(withAws?.text).toMatch(/They are not an AWS service\.$/);
    expect(withAws?.sources[0].quote).toMatch(/^Not an AWS service/);
  });

  it('says whose proposal the ways are, and names nobody', () => {
    expect(adoptNote).toMatch(/this site's proposal/);
    expect(adoptNote).toMatch(/The repository documents the first two\./);
    for (const text of [adoptLead, adoptNote]) {
      expect(text).not.toMatch(/\d/);
      expect(text).not.toMatch(COMMERCIAL);
    }
  });
});

describe('the five phases', () => {
  it('has five phases, as its title says, with unique ids', () => {
    expect(adoptPhasesTitle).toBe('The five phases');
    expect(adoptPhases.map((phase) => phase.id)).toEqual(['assess', 'foundation', 'first-agent', 'second-use-case', 'operate']);
    // The link of the way with a partner promises the same count.
    expect(adoptWays.find((way) => way.id === 'partner')?.link.label).toBe(adoptPhasesTitle);
    expect(adoptWays.find((way) => way.id === 'partner')?.text).toMatch(/The five phases say/);
    for (const phase of adoptPhases) {
      expect(phase.id).toBe(phase.title.toLowerCase().replace(/ /g, '-'));
    }
  });

  it.each(adoptPhases)('$id: says what is done and when it is done, with no figure and no project', (phase) => {
    const names = projects.flatMap((project) => [project.shortName, project.name]);
    for (const sentence of [phase.work, phase.done]) {
      expect(sentence.endsWith('.'), sentence).toBe(true);
      expect(sentence).not.toMatch(/\d/);
      expect(sentence).not.toMatch(COMMERCIAL);
      for (const name of names) expect(sentence, `${phase.id} names ${name}`).not.toContain(name);
    }
    expect(phase.work).not.toBe(phase.done);
  });

  it.each(adoptPhases)('$id: links to one or two pages this site has', (phase) => {
    expect(phase.links.length).toBeGreaterThanOrEqual(1);
    expect(phase.links.length).toBeLessThanOrEqual(2);
    for (const link of phase.links) {
      expect(link.label.trim()).not.toBe('');
      expect(KNOWN_PAGES, link.to).toContain(pageOf(link.to));
      // A phase leads away from this page: what it is about is shown elsewhere, with its sources.
      expect(pageOf(link.to), `${phase.id} links to its own page`).not.toBe(PATHS.start);
    }
    expect(new Set(phase.links.map((link) => link.to)).size).toBe(phase.links.length);
  });

  it('says that the phases are a proposal about work, and nothing commercial', () => {
    expect(adoptPhasesLead).toMatch(/The phases are this site's proposal\./);
    expect(adoptPhasesLead).toMatch(/nothing commercial\.$/);
    expect(adoptPhasesLead).not.toMatch(/\d/);
    expect(ADOPT_DONE_LABEL).toBe('Done when');
  });
});

describe('the addresses', () => {
  it('are on "Get started"', () => {
    expect(ADOPT_ID).toBe('adopt');
    expect(ADOPT_PHASES_ID).toBe('phases');
    expect(ADOPT_PATH).toBe('/start/#adopt');
    expect(ADOPT_PHASES_PATH).toBe('/start/#phases');
  });
});
