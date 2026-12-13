/**
 * Browser gates for the ways to adopt the samples with a team: "Four ways to adopt" with the five
 * phases on Get started, the build day on the Workshop page, the brief on the concept page with
 * its print, the sixth role card on Home, and the entries of the glossary and the FAQ that lead to
 * them.
 *
 * What a unit test cannot see is checked here: that a link to a part of a page really brings that
 * part to the top of the window, that the printed brief is the sheet alone and fits on one sheet
 * of paper, that the mark of a print does not outlive the page, that the sections are in the page
 * before any script has run, and that every new part stays inside the window.
 */
import { expect, test, type Page } from '@playwright/test';
import { escapeRegExp, href } from './routes';

const HOME = '/';
const START = '/start/';
const FAQ = '/start/faq/';
const WHICH_PROJECT = '/start/which-project/';
const PREREQUISITES = '/start/prerequisites/';
const WORKSHOP = '/projects/workshop/';
const CONCEPT = '/concepts/agent-factory/';
const GLOSSARY = '/concepts/glossary/';
const SECURITY = '/reference/security/';

const REFLOW_WIDTHS = [320, 390, 768, 1100, 1440];
const WAY_IDS = ['own', 'workshop', 'partner', 'aws-team'];
const PHASE_IDS = ['assess', 'foundation', 'first-agent', 'second-use-case', 'operate'];
const AGENDA_IDS = ['module-1', 'module-2', 'module-3a', 'module-3b', 'module-4', 'module-5', 'close'];
const DAY_CHECK_IDS = ['account', 'region', 'deploy', 'cost', 'teardown'];
const BRIEF_ROW_IDS = ['problem', 'approach', 'place', 'routes', 'repository', 'limits', 'next'];

/** The margins a browser prints with when the page asks for none: about a centimetre, or half an inch. */
const PRINT_MARGIN = { top: '0.5in', bottom: '0.5in', left: '0.5in', right: '0.5in' };

async function overflow(page: Page) {
  return page.evaluate(() => Math.max(document.documentElement.scrollWidth, document.body.scrollWidth) - window.innerWidth);
}

async function expectNoOverflowAt(page: Page, widths: readonly number[], what: string) {
  const height = page.viewportSize()?.height ?? 900;
  for (const width of widths) {
    await page.setViewportSize({ width, height });
    await page.waitForFunction((expected) => window.innerWidth === expected, width);
    expect(await overflow(page), `${what} at ${width}px`).toBeLessThanOrEqual(0);
  }
}

/**
 * True when the address names the part and the browser has brought it up: its top is in the upper
 * part of the window, or the page is at its end and cannot be scrolled further. That a part is
 * somewhere in the window is not enough, because a part that stands close under its link is in the
 * window before anything has moved.
 */
async function landedOn(page: Page, route: string, id: string) {
  await expect(page).toHaveURL(new RegExp(`${escapeRegExp(href(route))}#${escapeRegExp(id)}$`));
  await expect
    .poll(
      () =>
        page.evaluate((target) => {
          const element = document.getElementById(target);
          if (!element) return 'no such element';
          const top = element.getBoundingClientRect().top;
          const atEnd = window.scrollY + window.innerHeight >= document.documentElement.scrollHeight - 2;
          if (top >= 0 && top <= window.innerHeight / 2) return 'at the top';
          return atEnd && top >= 0 && top < window.innerHeight ? 'at the top' : `top at ${Math.round(top)}px`;
        }, id),
      { message: `${route}#${id} is brought to the top of the window` },
    )
    .toBe('at the top');
}

/** Sheets of paper in a PDF: its page objects. */
function sheets(pdf: Buffer): number {
  return (pdf.toString('latin1').match(/\/Type\s*\/Page(?![A-Za-z])/g) ?? []).length;
}

/** Replaces the browser's print dialog with a counter, before the page's own script runs. */
async function countPrints(page: Page) {
  await page.addInitScript(() => {
    const counter = window as unknown as { printed?: number };
    window.print = () => {
      counter.printed = (counter.printed ?? 0) + 1;
    };
  });
}

test.describe('four ways to adopt', () => {
  test('stand after the first minutes: four cards, then five phases with what counts as done', async ({ page }) => {
    await page.goto(href(START) + '#adopt');
    await landedOn(page, START, 'adopt');
    const section = page.locator('#adopt');
    await expect(section.getByRole('heading', { level: 2 })).toHaveText('Four ways to adopt');

    const cards = section.locator('li[data-adopt-way]');
    await expect(cards).toHaveCount(WAY_IDS.length);
    expect(await cards.evaluateAll((items) => items.map((item) => item.getAttribute('data-adopt-way')))).toEqual(WAY_IDS);
    for (const card of await cards.all()) {
      await expect(card.getByRole('heading', { level: 3 })).toBeVisible();
      // One link of the site in each card, under its text.
      await expect(card.locator('a:not([target])')).toHaveCount(1);
    }

    const phases = section.locator('#phases');
    await expect(phases.getByRole('heading', { level: 3, name: 'The five phases' })).toBeVisible();
    const steps = phases.locator('li[data-adopt-phase]');
    await expect(steps).toHaveCount(PHASE_IDS.length);
    expect(await steps.evaluateAll((items) => items.map((item) => item.getAttribute('data-adopt-phase')))).toEqual(PHASE_IDS);
    for (const step of await steps.all()) await expect(step.getByText('Done when', { exact: true })).toBeVisible();

    // After the first minutes of every project, before support.
    const order = await page.locator('main section[id]').evaluateAll((sections) => sections.map((item) => item.id));
    expect(order.indexOf('adopt')).toBeGreaterThan(order.indexOf('blueprint'));
    expect(order.indexOf('support')).toBeGreaterThan(order.indexOf('phases'));
  });

  test('leads to the phases and to the first minutes inside the page', async ({ page }) => {
    await page.goto(href(START) + '#adopt');
    await landedOn(page, START, 'adopt');
    await page.locator('[data-adopt-way="partner"]').getByRole('link', { name: 'The five phases', exact: true }).click();
    await landedOn(page, START, 'phases');

    await page.locator('[data-adopt-way="own"]').getByRole('link', { name: 'First ten minutes by project', exact: true }).click();
    await landedOn(page, START, 'first');

    // And from the first minutes to the four ways, for a reader who came with a team.
    await page.locator('#first').getByRole('link', { name: 'four ways to adopt', exact: true }).click();
    await landedOn(page, START, 'adopt');
  });

  test('leads to the build day, to the brief and to the pages behind a phase', async ({ page }) => {
    await page.goto(href(START) + '#adopt');
    await page.locator('[data-adopt-way="workshop"]').getByRole('link', { name: 'Run it as a build day', exact: true }).click();
    await landedOn(page, WORKSHOP, 'build-day');

    await page.goto(href(START) + '#adopt');
    await page.locator('[data-adopt-way="aws-team"]').getByRole('link', { name: 'The idea on one page', exact: true }).click();
    await landedOn(page, CONCEPT, 'brief');

    await page.goto(href(START) + '#phases');
    await page.locator('[data-adopt-phase="assess"]').getByRole('link', { name: 'The three routes', exact: true }).click();
    await landedOn(page, WHICH_PROJECT, 'by-route');

    await page.goto(href(START) + '#phases');
    await page.locator('[data-adopt-phase="foundation"]').getByRole('link', { name: 'Security controls by layer', exact: true }).click();
    await landedOn(page, SECURITY, 'controls');
  });

  test('stays inside the window at every reflow width', async ({ page }) => {
    await page.goto(href(START) + '#adopt');
    await expectNoOverflowAt(page, REFLOW_WIDTHS, 'the four ways and the five phases');
  });
});

test.describe('the build day', () => {
  test('is where its link lands: an agenda of seven steps and a list of five checks', async ({ page }) => {
    await page.goto(href(WORKSHOP) + '#build-day');
    await landedOn(page, WORKSHOP, 'build-day');
    const day = page.locator('#build-day');
    await expect(day.getByRole('heading', { level: 2 })).toHaveText('Run it as a build day');

    const agenda = day.locator('ol[data-build-day-agenda] > li[data-agenda-item]');
    await expect(agenda).toHaveCount(AGENDA_IDS.length);
    expect(await agenda.evaluateAll((items) => items.map((item) => item.getAttribute('data-agenda-item')))).toEqual(AGENDA_IDS);
    // The Workshop gives a time for its first module, and the agenda repeats no other.
    await expect(day.locator('[data-agenda-item="module-1"]')).toContainText('About 15 to 20 minutes');
    await expect(day.locator('[data-kind="close"]')).toHaveCount(1);
    await expect(day.locator('[data-build-day-note="module-5"]')).toBeVisible();

    const checks = day.locator('[data-build-day-checks] li[data-day-check]');
    await expect(checks).toHaveCount(DAY_CHECK_IDS.length);
    expect(await checks.evaluateAll((items) => items.map((item) => item.getAttribute('data-day-check')))).toEqual(DAY_CHECK_IDS);

    // The two durations, each in front of the document of the Workshop that gives it.
    const durations = day.locator('[data-build-day-durations]');
    await expect(durations).toContainText('about 3.5 to 4.5 hours with Module 5');
    await expect(durations).toContainText('about 3 to 4 hours without it');
    await expect(durations.locator('a[target="_blank"]')).toHaveCount(2);
  });

  test('opens the note of a fact where the reader asks for it', async ({ page }) => {
    await page.goto(href(WORKSHOP) + '#build-day');
    const cost = page.locator('[data-day-check="cost"]');
    const note = cost.locator('details');
    await expect(note.locator('p')).toBeHidden();
    await note.locator('summary').click();
    await expect(note.locator('p')).toBeVisible();
    expect(await overflow(page)).toBeLessThanOrEqual(0);
  });

  test('leads to the tracks, the facts and the teardown inside the page', async ({ page }) => {
    await page.goto(href(WORKSHOP) + '#build-day');
    const day = page.locator('#build-day');
    await day.getByRole('link', { name: 'The three tracks', exact: true }).click();
    await landedOn(page, WORKSHOP, 'tracks');

    await page.goto(href(WORKSHOP) + '#build-day');
    await day.getByRole('link', { name: 'At a glance', exact: true }).click();
    await landedOn(page, WORKSHOP, 'at-a-glance');

    await page.goto(href(WORKSHOP) + '#build-day');
    await day.getByRole('link', { name: 'Teardown and what stays behind', exact: true }).click();
    await landedOn(page, WORKSHOP, 'teardown');
  });

  test('leads to the prerequisites and, at the end of the day, to the self-check', async ({ page }) => {
    await page.goto(href(WORKSHOP) + '#build-day');
    await page.locator('[data-day-check="deploy"]').getByRole('link', { name: 'Workshop prerequisites', exact: true }).click();
    await landedOn(page, PREREQUISITES, 'workshop');

    await page.goto(href(WORKSHOP) + '#build-day');
    await page.locator('[data-agenda-item="close"]').getByRole('link', { name: 'Production readiness self-check', exact: true }).click();
    await landedOn(page, SECURITY, 'self-check');
  });

  test('stays inside the window at every reflow width', async ({ page }) => {
    await page.goto(href(WORKSHOP) + '#build-day');
    await page.locator('[data-day-check="teardown"] details summary').click();
    await expectNoOverflowAt(page, REFLOW_WIDTHS, 'the build day');
  });
});

test.describe('the idea on one page', () => {
  test('is where its link lands: a sheet of seven rows, and beside it how it is used', async ({ page }) => {
    await page.goto(href(CONCEPT) + '#brief');
    await landedOn(page, CONCEPT, 'brief');
    const brief = page.locator('#brief');
    await expect(brief.getByRole('heading', { level: 2 })).toHaveText('The idea on one page');
    const rows = brief.locator('#brief-sheet [data-brief-row]');
    await expect(rows).toHaveCount(BRIEF_ROW_IDS.length);
    expect(await rows.evaluateAll((items) => items.map((item) => item.getAttribute('data-brief-row')))).toEqual(BRIEF_ROW_IDS);
    await expect(brief.locator('[data-brief-use]')).toBeVisible();
    await expect(brief.getByRole('button', { name: 'Print the brief' })).toBeVisible();
    // The last section of the page.
    const order = await page.locator('main section[id]').evaluateAll((sections) => sections.map((item) => item.id));
    expect(order[order.length - 1]).toBe('brief');
  });

  test('leads from a row to a part of the same page, and to the page that says it at length', async ({ page }) => {
    await page.goto(href(CONCEPT) + '#brief');
    const sheet = page.locator('#brief-sheet');
    await sheet.locator('[data-brief-row="problem"]').getByRole('link', { name: 'Why the platform comes first', exact: true }).click();
    await landedOn(page, CONCEPT, 'platform-first');

    await page.goto(href(CONCEPT) + '#brief');
    await sheet.locator('[data-brief-row="next"]').getByRole('link', { name: 'Four ways to adopt', exact: true }).click();
    await landedOn(page, START, 'adopt');

    await page.goto(href(CONCEPT) + '#brief');
    await sheet.locator('[data-brief-row="routes"]').getByRole('link', { name: 'The three routes', exact: true }).click();
    await landedOn(page, WHICH_PROJECT, 'by-route');
  });

  test('prints the sheet alone', async ({ page }) => {
    await countPrints(page);
    await page.goto(href(CONCEPT) + '#brief');
    const sheet = page.locator('#brief-sheet');
    await page.getByRole('button', { name: 'Print the brief' }).click();
    expect(await page.evaluate(() => (window as unknown as { printed?: number }).printed)).toBe(1);
    await expect(page.locator('html')).toHaveAttribute('data-print', 'brief-sheet');

    await page.emulateMedia({ media: 'print' });
    await expect(sheet).toBeVisible();
    await expect(sheet.locator('[data-brief-row]').first()).toBeVisible();
    await expect(sheet.locator('[data-brief-row]').last()).toBeVisible();
    await expect(sheet).toContainText('https://aws-samples.github.io/sample-ai-agent-factory/');
    // The paper carries the sheet: not the page around it, not the button, not the links that paper cannot follow.
    await expect(page.locator('h1')).toBeHidden();
    await expect(page.locator('#brief').getByRole('heading', { level: 2 })).toBeHidden();
    await expect(page.locator('[data-brief-print]')).toBeHidden();
    await expect(page.locator('[data-brief-use]')).toBeHidden();
    await expect(page.getByRole('contentinfo')).toBeHidden();
    expect(await sheet.locator('[data-screen-only]').count()).toBe(BRIEF_ROW_IDS.length);
    for (const line of await sheet.locator('[data-screen-only]').all()) await expect(line).toBeHidden();
    const strays = await page.evaluate(() => {
      const kept = document.getElementById('brief-sheet') as HTMLElement;
      return Array.from(document.body.querySelectorAll<HTMLElement>('*'))
        .filter((element) => element !== kept && !kept.contains(element) && !element.contains(kept))
        .filter((element) => element.getClientRects().length > 0)
        .map((element) => `${element.tagName.toLowerCase()}.${element.className}`);
    });
    expect(strays, 'elements outside the sheet that would be printed').toEqual([]);
    // The sheet begins at the first line of the paper, with no frame of the page around it.
    const place = await sheet.evaluate((element) => {
      const box = element.getBoundingClientRect();
      return { top: Math.round(box.top + window.scrollY), left: Math.round(box.left) };
    });
    expect(place).toEqual({ top: 0, left: 0 });
    // A label stands beside its text on paper, whatever the width of the window was.
    const row = await sheet.locator('[data-brief-row="problem"]').evaluate((element) => {
      const label = (element.querySelector('dt') as HTMLElement).getBoundingClientRect();
      const text = (element.querySelector('dd') as HTMLElement).getBoundingClientRect();
      return { sameLine: Math.abs(label.top - text.top) <= 2, beside: text.left >= label.right };
    });
    expect(row).toEqual({ sameLine: true, beside: true });
    // Plain paper, also where the reader has the browser print backgrounds.
    const paper = await sheet.evaluate((element) => [getComputedStyle(document.body).backgroundColor, getComputedStyle(element).backgroundColor]);
    expect(paper).toEqual(['rgba(0, 0, 0, 0)', 'rgba(0, 0, 0, 0)']);

    // After the print the mark is gone, and a print from the browser's menu prints the whole page again.
    await page.evaluate(() => window.dispatchEvent(new Event('afterprint')));
    await expect(page.locator('html')).not.toHaveAttribute('data-print', 'brief-sheet');
    await expect(page.locator('h1')).toBeVisible();
    await expect(sheet.locator('[data-screen-only]').first()).toBeVisible();
    await page.emulateMedia({ media: 'screen' });
    await expect(page.locator('[data-brief-print]')).toBeVisible();
  });

  test('fits on one sheet of A4 and of Letter, where the page without the mark takes several', async ({ page }) => {
    await countPrints(page);
    await page.goto(href(CONCEPT) + '#brief');
    for (const format of ['A4', 'Letter'] as const) {
      await page.getByRole('button', { name: 'Print the brief' }).click();
      await expect(page.locator('html')).toHaveAttribute('data-print', 'brief-sheet');
      const pdf = await page.pdf({ format, margin: PRINT_MARGIN });
      expect(sheets(pdf), `the brief on ${format}`).toBe(1);
      // The browser says when a print is over, and the page takes its mark off.
      await expect(page.locator('html')).not.toHaveAttribute('data-print', 'brief-sheet');
    }
    // The count above is a count of sheets: the same page without the mark is a print of many.
    const whole = await page.pdf({ format: 'A4', margin: PRINT_MARGIN });
    expect(sheets(whole)).toBeGreaterThan(3);
  });

  test('leaves no mark behind when the reader moves on before the print is over', async ({ page }) => {
    await countPrints(page);
    await page.goto(href(CONCEPT) + '#brief');
    await page.getByRole('button', { name: 'Print the brief' }).click();
    await expect(page.locator('html')).toHaveAttribute('data-print', 'brief-sheet');
    // No "afterprint" has come. A link of the sheet takes the reader to another page of the site.
    await page.locator('#brief-sheet [data-brief-row="limits"]').getByRole('link', { name: 'Support envelope', exact: true }).click();
    await expect(page).toHaveURL(new RegExp(`${escapeRegExp(href('/reference/support-envelope/'))}$`));
    await expect(page.locator('html')).not.toHaveAttribute('data-print', /.*/);
    await page.emulateMedia({ media: 'print' });
    await expect(page.locator('h1')).toBeVisible();
  });

  test('stays inside the window at every reflow width', async ({ page }) => {
    await page.goto(href(CONCEPT) + '#brief');
    await expectNoOverflowAt(page, REFLOW_WIDTHS, 'the brief');
  });
});

test.describe('the ways in from Home, the glossary and the FAQ', () => {
  test('sends the sixth role, who decides and does not deploy, to the brief', async ({ page }) => {
    await page.goto(href(HOME));
    const roles = page.locator('[aria-labelledby="personas-heading"]');
    await expect(roles.locator('li[data-card]')).toHaveCount(6);
    const last = roles.locator('li[data-card]').last();
    await expect(last.getByRole('heading', { level: 3 })).toHaveText('Business sponsor');
    await last.getByRole('link', { name: 'Start with the brief', exact: true }).click();
    await landedOn(page, CONCEPT, 'brief');
  });

  test('keeps the six role cards inside the window at every reflow width', async ({ page }) => {
    await page.goto(href(HOME));
    await page.locator('[aria-labelledby="personas-heading"]').scrollIntoViewIfNeeded();
    await expectNoOverflowAt(page, REFLOW_WIDTHS, 'the role cards');
  });

  test('names the terms of this site in the glossary and leads from each to the page that uses it', async ({ page }) => {
    await page.goto(href(GLOSSARY));
    const line = page.locator('[data-site-terms]');
    await expect(line.locator('a')).toHaveCount(4);
    await line.getByRole('link', { name: 'Build day', exact: true }).click();
    await landedOn(page, GLOSSARY, 'build-day');
    const entry = page.locator('dt#build-day + dd');
    await entry.getByRole('link', { name: 'Run it as a build day', exact: true }).click();
    await landedOn(page, WORKSHOP, 'build-day');

    await page.goto(href(GLOSSARY) + '#readiness-self-check');
    await page.locator('dt#readiness-self-check + dd').getByRole('link', { name: 'Production readiness self-check', exact: true }).click();
    await landedOn(page, SECURITY, 'self-check');
  });

  test('answers in the FAQ whether a team needs a partner, and leads to the four ways', async ({ page }) => {
    await page.goto(href(FAQ) + '#adopt-with-a-team');
    await landedOn(page, FAQ, 'adopt-with-a-team');
    const answer = page.locator('#adopt-with-a-team');
    await expect(answer).toContainText('Does it take a partner, or AWS, to use these samples?');
    await answer.getByRole('link', { name: 'Four ways to adopt', exact: true }).click();
    await landedOn(page, START, 'adopt');

    await page.goto(href(FAQ) + '#workshop-build-day');
    await page.locator('#workshop-build-day').getByRole('link', { name: 'Run it as a build day', exact: true }).click();
    await landedOn(page, WORKSHOP, 'build-day');
  });
});

test.describe('before any script has run', () => {
  test.use({ javaScriptEnabled: false });

  test('the four ways and the five phases are in the page, and their links inside the page work', async ({ page }) => {
    await page.goto(href(START));
    await expect(page.locator('#adopt li[data-adopt-way]')).toHaveCount(WAY_IDS.length);
    await expect(page.locator('#phases li[data-adopt-phase]')).toHaveCount(PHASE_IDS.length);
    await page.locator('[data-adopt-way="partner"]').getByRole('link', { name: 'The five phases', exact: true }).click();
    await landedOn(page, START, 'phases');
  });

  test('the build day is in the page, with the notes of its facts behind a disclosure of the browser', async ({ page }) => {
    await page.goto(href(WORKSHOP));
    const day = page.locator('#build-day');
    await expect(day.locator('li[data-agenda-item]')).toHaveCount(AGENDA_IDS.length);
    await expect(day.locator('li[data-day-check]')).toHaveCount(DAY_CHECK_IDS.length);
    const note = day.locator('[data-day-check="deploy"] details');
    await note.locator('summary').click();
    await expect(note.locator('p')).toBeVisible();
    await day.getByRole('link', { name: 'The three tracks', exact: true }).click();
    await landedOn(page, WORKSHOP, 'tracks');
  });

  test('the brief is in the page, without a button that could do nothing', async ({ page }) => {
    await page.goto(href(CONCEPT));
    const brief = page.locator('#brief');
    await expect(brief.locator('#brief-sheet [data-brief-row]')).toHaveCount(BRIEF_ROW_IDS.length);
    await expect(brief.locator('[data-brief-print]')).toBeHidden();
    await expect(brief.getByRole('button')).toHaveCount(0);
    // The browser's own print still prints the page, and the links of the sheet lead on.
    await expect(brief.locator('#brief-sheet [data-screen-only] a').first()).toBeVisible();
  });
});
