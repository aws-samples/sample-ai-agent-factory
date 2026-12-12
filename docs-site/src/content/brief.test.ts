/**
 * Invariants of the brief.
 *
 * `facts.test.ts` reads every source pointer of `brief.ts` against the repository. This file holds
 * what is particular to the module: that the brief says nothing the site does not say elsewhere.
 * Each row is tied to the module its words come from, and the sentences that come out are pinned,
 * so that a change to the picture, the questions, the routes or the projects is read once more as
 * a line of the brief.
 */
import { describe, expect, it } from 'vitest';

import { adoptionRoutes, routesLadder } from './adoptionRoutes';
import { BRIEF_PLATFORM_PARTS, BRIEF_PRINT_LABEL, briefFoot, briefKicker, briefLead, briefRows, briefTitle, briefUse } from './brief';
import { projects } from './data';
import { SITE_URL } from './links';
import { picture, pictureUses, platformQuestions, platformQuestionsLead } from './platformPicture';
import { ADOPT_PATH, BRIEF_ID, BRIEF_PATH, BRIEF_SHEET_ID, PATHS, projectPath, SELF_CHECK_PATH } from '../paths';

const KNOWN_PAGES = [...Object.values(PATHS), ...projects.map((project) => projectPath(project.id))];

function row(id: string) {
  const found = briefRows.find((entry) => entry.id === id);
  if (!found) throw new Error(`the brief has no row "${id}"`);
  return found;
}

describe('the brief', () => {
  it('has seven rows, as its lead says, in the order of the sheet', () => {
    expect(briefTitle).toBe('The idea on one page');
    expect(briefKicker).toBe(briefTitle);
    expect(briefLead).toMatch(/Seven lines,/);
    expect(briefRows.map((entry) => entry.id)).toEqual(['problem', 'approach', 'place', 'routes', 'repository', 'limits', 'next']);
    expect(new Set(briefRows.map((entry) => entry.label)).size).toBe(briefRows.length);
  });

  it('carries no figure: none in a row, none in a list, none in the foot', () => {
    for (const entry of briefRows) {
      expect(entry.label, entry.id).not.toMatch(/\d/);
      expect(entry.text, entry.id).not.toMatch(/\d/);
      for (const item of entry.items ?? []) expect(`${item.name ?? ''} ${item.text}`, entry.id).not.toMatch(/\d/);
    }
    // The license is a name with a digit in it, not a figure.
    expect(briefFoot.text.replace('MIT-0', '')).not.toMatch(/\d/);
    for (const point of briefUse.points) expect(point).not.toMatch(/\d/);
  });

  it.each(briefRows)('$id: ends as a sentence and leads to a page this site has', (entry) => {
    expect(entry.text.endsWith('.'), entry.id).toBe(true);
    expect(entry.more.length).toBeGreaterThan(0);
    for (const link of entry.more) {
      expect(link.label.trim()).not.toBe('');
      expect(KNOWN_PAGES, link.to).toContain(link.to.split('#')[0]);
    }
  });
});

describe('where each row comes from', () => {
  it('the problem: the opening of "Why the platform comes first" and its three questions', () => {
    expect(row('problem').text).toBe(
      'Pilots rarely stall on the model. They stall on three questions that every agent raises again: production readiness, cost and governance.',
    );
    expect(platformQuestions).toHaveLength(3);
    expect(platformQuestionsLead.startsWith('Pilots rarely stall on the model. They stall on three questions that every agent raises again')).toBe(true);
    expect(row('problem').more[0].to).toBe(`${PATHS.conceptsAgentFactory}#platform-first`);
  });

  it('the approach: the parts of the platform as the picture lists them', () => {
    expect(row('approach').text).toBe(
      'Build the shared layer once and govern it in one place: gateways for models and tools, a runtime, identity, registries, policy, delivery, observability and cost attribution. Every new agent begins with what is already there.',
    );
    expect(picture.platform.text).toContain(BRIEF_PLATFORM_PARTS);
    expect(picture.platform.text).toMatch(/built once and governed in one place\.$/);
  });

  it('where it sits: the lines of the picture, its three uses, its data and its security', () => {
    expect(row('place').text).toBe(
      'Agents do three kinds of work: software delivery, day-to-day work and business processes. They share one governed platform. Under it lies data that agents are allowed to reach, and can trust. Identity, policy and guardrails are part of the design from the first agent, not something added once a pilot is stuck.',
    );
    expect(pictureUses).toHaveLength(3);
    expect(picture.heading.lines).toHaveLength(2);
    expect(row('place').text).toContain(picture.heading.lines[1]);
    expect(row('place').text).toContain(picture.data.line);
    expect(row('place').text.endsWith(picture.security.text)).toBe(true);
  });

  it('three routes: the names of the routes, in their order', () => {
    const routes = row('routes');
    expect(adoptionRoutes).toHaveLength(3);
    expect(routes.ordered).toBe(true);
    expect(routes.items?.map((item) => item.text)).toEqual(adoptionRoutes.map((route) => route.name));
    expect(routes.items?.map((item) => item.text)).toEqual([
      'Keep the stack you have',
      'Managed runtime, your own gateway',
      'The whole platform on managed services',
    ]);
    // The page on the routes says the same of them.
    expect(routes.text).toMatch(/No route is final\.$/);
    expect(routesLadder.lead.startsWith('No route is final.')).toBe(true);
  });

  it('in the repository: the four projects by their short names and taglines, in the order of the journey', () => {
    const repository = row('repository');
    expect(projects).toHaveLength(4);
    expect(repository.text).toMatch(/^Four samples, one for each stage of the journey\./);
    expect(repository.items).toEqual(projects.map((project) => ({ name: project.shortName, text: project.tagline })));
    expect(repository.ordered).toBeUndefined();
    expect(repository.sources?.[0].quote).toMatch(/self-contained .* adopted independently\.$/);
  });

  it('what it is not: the root README, in three denials', () => {
    const limits = row('limits');
    expect(limits.text).toMatch(/^Sample code\. Not an AWS service, not a security-reviewed product and not a compliance attestation\./);
    expect(limits.sources?.map((source) => source.quote)).toEqual([
      'Not an AWS service, AppSec-reviewed product, or compliance attestation.',
      'Each project documents its tested regions, prerequisites, and known limitations.',
    ]);
    expect(limits.more[0].to).toBe(PATHS.referenceSupportEnvelope);
  });

  it('the next step: the self-check and the four ways', () => {
    expect(row('next').more.map((link) => link.to)).toEqual([SELF_CHECK_PATH, ADOPT_PATH]);
  });

  it('rows made of other modules carry no source of their own, and the two README rows do', () => {
    expect(briefRows.filter((entry) => entry.sources).map((entry) => entry.id)).toEqual(['repository', 'limits']);
  });
});

describe('the foot of the sheet and the lines beside it', () => {
  it('restates the license and the caution of the root README, each with its line', () => {
    expect(briefFoot.text).toBe('MIT-0 License. Bundled subprojects retain their own licenses. Review architecture, security, and costs before use.');
    expect(briefFoot.sources.map((source) => source.heading)).toEqual(['License', 'License', 'What This Is']);
    for (const source of briefFoot.sources) expect(briefFoot.text.replace(/\./g, '')).toContain(source.quote.replace(/\..*$/, ''));
  });

  it('prints the address of this site as the root README gives it', () => {
    expect(briefFoot.origin).toBe(SITE_URL);
    expect(briefFoot.originSource).toMatchObject({ file: 'README.md', heading: 'Documentation Site', quote: SITE_URL });
    expect(SITE_URL).toMatch(/^https:\/\/[\w.-]+\/[\w-]+\/$/);
  });

  it('says how the brief is used, and names its button', () => {
    expect(briefUse.points).toHaveLength(3);
    expect(BRIEF_PRINT_LABEL).toBe('Print the brief');
  });

  it('has its address on the concept page', () => {
    expect(BRIEF_ID).toBe('brief');
    expect(BRIEF_SHEET_ID).toBe('brief-sheet');
    expect(BRIEF_PATH).toBe('/concepts/agent-factory/#brief');
  });
});
