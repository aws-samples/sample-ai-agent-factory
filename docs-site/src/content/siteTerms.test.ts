/**
 * The entries this site adds for its own pages: four terms of the glossary, three questions of
 * the FAQ and the sixth role card of Home.
 *
 * `facts.test.ts` reads every source pointer of the glossary and of the FAQ against the
 * repository. This file holds what is particular to these entries: that each one says what the
 * page it leads to says, and that it leads there.
 */
import { describe, expect, it } from 'vitest';

import { adoptionRoutes } from './adoptionRoutes';
import { adoptTitle, adoptWays } from './adoptWays';
import { briefTitle } from './brief';
import { buildDayDurations, buildDayTitle, dayChecks } from './buildDay';
import { personas, projects } from './data';
import { faq } from './faq';
import { glossary, type GlossaryTerm } from './glossary';
import { platformQuestions } from './platformPicture';
import { readinessStatements } from './readiness';
import { securityLayers } from './securityLayers';
import { ADOPT_PATH, BRIEF_PATH, BUILD_DAY_PATH, PATHS, projectPath, SELF_CHECK_PATH } from '../paths';

const KNOWN_PAGES = [...Object.values(PATHS), ...projects.map((project) => projectPath(project.id))];

/** The terms of this site, as opposed to the terms of the four projects. */
const SITE_TERMS = ['route', 'security-layer', 'readiness-self-check', 'build-day'];

function term(id: string): GlossaryTerm {
  const found = glossary.find((entry) => entry.id === id);
  if (!found) throw new Error(`the glossary has no term "${id}"`);
  return found;
}

function question(id: string) {
  const found = faq.find((entry) => entry.id === id);
  if (!found) throw new Error(`the FAQ has no question "${id}"`);
  return found;
}

describe('the glossary as a whole', () => {
  it('gives every term an id of its own, and relates only terms it has', () => {
    const ids = glossary.map((entry) => entry.id);
    expect(new Set(ids).size).toBe(ids.length);
    for (const entry of glossary) {
      for (const related of entry.seeAlso ?? []) {
        expect(ids, `${entry.id} relates to "${related}"`).toContain(related);
        expect(related, entry.id).not.toBe(entry.id);
      }
    }
  });

  it('leads from a term of this site to a page this site has, and from no other term', () => {
    expect(glossary.filter((entry) => entry.onSite).map((entry) => entry.id)).toEqual(SITE_TERMS);
    for (const id of SITE_TERMS) {
      const entry = term(id);
      expect(KNOWN_PAGES, id).toContain(entry.onSite?.to.split('#')[0]);
      expect(entry.onSite?.label.trim(), id).not.toBe('');
      // A term of this site still rests on a line of the repository.
      expect(entry.source?.file, id).toBeTruthy();
      expect(entry.source?.quote, id).toBeTruthy();
      expect(entry.perProjectMeaning, id).toBeUndefined();
      // The glossary page says of these terms that each says whose it is.
      expect(entry.definition, id).toMatch(/this site's (reading|proposal|own)/);
    }
  });
});

describe('the four terms of this site', () => {
  it('route: three of them, to the same contracts, and the reading is this site\'s', () => {
    const entry = term('route');
    expect(adoptionRoutes).toHaveLength(3);
    expect(entry.definition).toMatch(/^One of three ways/);
    expect(entry.definition).toContain("The routes are this site's reading.");
    expect(entry.onSite?.to).toBe(`${PATHS.whichProject}#by-route`);
    expect(entry.seeAlso).toContain('capability-contract');
  });

  it('security layer: names the layers of the Security page, in their order', () => {
    const entry = term('security-layer');
    const names = securityLayers.map((layer) => layer.name.toLowerCase());
    expect(names).toEqual(['identity', 'access', 'content', 'network and data', 'evidence']);
    expect(entry.definition).toContain(`: ${names.join(', ')}.`);
    expect(entry.definition).toContain("The grouping is this site's reading.");
    expect(entry.onSite?.to).toBe(`${PATHS.referenceSecurity}#controls`);
  });

  it('production readiness self-check: names the three questions, and says where the ticks go', () => {
    const entry = term('readiness-self-check');
    const questions = platformQuestions.map((item) => item.title.toLowerCase());
    expect(questions).toEqual(['production readiness', 'cost', 'governance']);
    expect(entry.definition).toContain(`under three questions: ${questions[0]}, ${questions[1]} and ${questions[2]}.`);
    expect(entry.definition).toContain('The ticks are stored nowhere and sent nowhere.');
    // Every statement of the self-check stands under one of those questions.
    for (const statement of readinessStatements) expect(platformQuestions.map((item) => item.id), statement.id).toContain(statement.questionId);
    expect(entry.onSite?.to).toBe(SELF_CHECK_PATH);
    expect(entry.source?.quote).toBe('with no web storage, no cookie and no request');
  });

  it('build day: the proposal is this site\'s, the modules and figures are the Workshop\'s', () => {
    const entry = term('build-day');
    expect(entry.definition).toContain("The build day is this site's proposal.");
    expect(entry.definition).toMatch(/are the Workshop's own\.$/);
    expect(entry.definition).not.toMatch(/\d/);
    expect(entry.onSite).toEqual({ label: buildDayTitle, to: BUILD_DAY_PATH });
    // The line it rests on is the one the section itself cites for the day's length.
    expect(entry.source).toEqual(buildDayDurations.guide.source);
  });

  it('relates the two terms of the Security page to each other', () => {
    expect(term('security-layer').seeAlso).toContain('readiness-self-check');
    expect(term('readiness-self-check').seeAlso).toContain('security-layer');
  });
});

describe('the three questions this site adds', () => {
  it('gives every question an id of its own and at least one source', () => {
    const ids = faq.map((entry) => entry.id);
    expect(new Set(ids).size).toBe(ids.length);
    for (const entry of faq) expect(entry.sources.length, entry.id).toBeGreaterThan(0);
  });

  it('leads from each of them to a page this site has', () => {
    for (const id of ['adopt-with-a-team', 'workshop-build-day', 'self-check-answers']) {
      const entry = question(id);
      expect(entry.links?.length, id).toBeGreaterThan(0);
      for (const link of entry.links ?? []) expect(KNOWN_PAGES, `${id}: ${link.href}`).toContain(link.href.split('#')[0]);
    }
  });

  it('adopting with a team: answers no, and names the ways of "Four ways to adopt"', () => {
    const entry = question('adopt-with-a-team');
    expect(entry.answer).toMatch(/^No\. /);
    expect(entry.projectIds).toEqual([]);
    expect(entry.links).toEqual([
      { label: adoptTitle, href: ADOPT_PATH },
      { label: briefTitle, href: BRIEF_PATH },
    ]);
    expect(adoptWays).toHaveLength(4);
    expect(entry.answer).toContain('a delivery partner');
    expect(entry.answer).toContain('its AWS team');
    // The same line of the root README as the first of the four ways.
    expect(entry.sources).toEqual(adoptWays[0].sources);
  });

  it('the build day: gives the figure of the guide, and the list of whoever runs the day', () => {
    const entry = question('workshop-build-day');
    expect(entry.answer).toMatch(/^Yes\. /);
    expect(entry.projectIds).toEqual(['workshop']);
    expect(entry.answer).toContain(`${buildDayDurations.guide.value.toLowerCase()} of modules`);
    expect(entry.sources[0]).toEqual(buildDayDurations.guide.source);
    expect(entry.sources[1]).toEqual(dayChecks.find((check) => check.id === 'account')?.also?.source);
    expect(entry.links).toEqual([{ label: buildDayTitle, href: BUILD_DAY_PATH }]);
    // One word of the answer for each line of the list.
    expect(dayChecks.map((check) => check.id)).toEqual(['account', 'region', 'deploy', 'cost', 'teardown']);
    expect(entry.answer).toContain('the accounts, the Region, the deploy before the day, the cost and the teardown');
  });

  it('the self-check: answers no, in the words its glossary term rests on', () => {
    const entry = question('self-check-answers');
    expect(entry.answer).toMatch(/^No\. /);
    expect(entry.answer).toContain('no web storage, no cookie and no request');
    expect(entry.sources).toEqual([term('readiness-self-check').source]);
    expect(entry.links).toEqual([{ label: 'Production readiness self-check', href: SELF_CHECK_PATH }]);
  });
});

describe('the role cards of Home', () => {
  it('has six, each with a role of its own, and each leads to a page this site has', () => {
    expect(personas).toHaveLength(6);
    expect(new Set(personas.map((persona) => persona.role)).size).toBe(personas.length);
    for (const persona of personas) expect(KNOWN_PAGES, persona.role).toContain(persona.to.split('#')[0]);
  });

  it('sends the sixth, who decides and does not deploy, to the brief', () => {
    const sponsor = personas[personas.length - 1];
    expect(sponsor.role).toBe('Business sponsor');
    // data.ts imports nothing, so the address is typed there. This holds it to the one in paths.ts.
    expect(sponsor.to).toBe(BRIEF_PATH);
    expect(sponsor.linkLabel).toBe('Start with the brief');
    expect(sponsor.text).not.toMatch(/\d/);
    expect(personas.filter((persona) => persona.to === BRIEF_PATH)).toHaveLength(1);
  });
});
