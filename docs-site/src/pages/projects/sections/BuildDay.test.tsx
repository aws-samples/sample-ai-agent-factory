import { render, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it } from 'vitest';
import {
  agendaTitle,
  buildDayAgenda,
  buildDayDurations,
  buildDayLead,
  buildDayShorter,
  buildDayTitle,
  closingStep,
  dayChecks,
  dayChecksNote,
  dayChecksTitle,
  moduleFiveNote,
  moduleOneTime,
} from '../../../content/buildDay';
import { factText, githubUrl } from '../../../content/facts';
import { BUILD_DAY_ID, PATHS, SELF_CHECK_PATH } from '../../../paths';
import { BuildDaySection } from './BuildDay';
import { WorkshopSections } from './WorkshopSections';

function renderSection() {
  return render(
    <MemoryRouter>
      <BuildDaySection />
    </MemoryRouter>,
  ).container;
}

const agenda = buildDayAgenda();

/** The accessible name of a small source link: its context, and that it leaves the site. */
function sourceName(context: string): string {
  return `source for ${context} (opens in new tab)`;
}

describe('<BuildDaySection> the agenda', () => {
  it('is a section with its title and a lead that says whose proposal the day is', () => {
    const page = renderSection();
    const section = page.querySelector(`section#${BUILD_DAY_ID}`) as HTMLElement;
    expect(within(section).getByRole('heading', { level: 2 })).toHaveTextContent(buildDayTitle);
    expect(section).toHaveTextContent(buildDayLead);
    expect(Array.from(section.querySelectorAll('h3')).map((heading) => heading.textContent)).toEqual([agendaTitle, dayChecksTitle]);
  });

  it('numbers the modules of the longest track, Module 5 and the last step, in that order', () => {
    const page = renderSection();
    const list = page.querySelector('ol[data-build-day-agenda]') as HTMLElement;
    const items = Array.from(list.querySelectorAll<HTMLElement>('li[data-agenda-item]'));
    expect(items.map((item) => item.dataset.agendaItem)).toEqual(agenda.map((item) => item.id));
    expect(items.map((item) => item.dataset.kind)).toEqual(agenda.map((item) => item.kind));
    items.forEach((item, index) => {
      expect(item).toHaveTextContent(`${agenda[index].name}: ${agenda[index].title}`);
      expect(item).toHaveTextContent(agenda[index].summary);
    });
  });

  it('links the line of every module to the document of the Workshop it comes from', () => {
    const page = renderSection();
    for (const item of agenda.filter((entry) => entry.kind === 'module')) {
      const step = page.querySelector(`[data-agenda-item="${item.id}"]`) as HTMLElement;
      const source = within(step).getByRole('link', { name: sourceName(`${item.name}: ${item.title}`) });
      expect(source, item.id).toHaveAttribute('href', githubUrl(item.source!));
    }
  });

  it('gives a time for Module 1 alone, the one module the Workshop gives a time for', () => {
    const page = renderSection();
    const first = page.querySelector('[data-agenda-item="module-1"]') as HTMLElement;
    expect(first).toHaveTextContent(moduleOneTime.value);
    expect(within(first).getByRole('link', { name: sourceName('the time of Module 1') })).toHaveAttribute('href', githubUrl(moduleOneTime.source!));
    const others = Array.from(page.querySelectorAll<HTMLElement>('[data-agenda-item]:not([data-agenda-item="module-1"])'));
    expect(others).toHaveLength(agenda.length - 1);
    for (const step of others) {
      expect(step.textContent, step.dataset.agendaItem).not.toMatch(/\d+ (minutes|hours)/);
      expect(step.querySelectorAll('a[href*="github.com"]').length).toBeLessThanOrEqual(1);
    }
  });

  it('ends with the step this site adds: no source, and the two pages the step needs', () => {
    const page = renderSection();
    const items = page.querySelectorAll<HTMLElement>('[data-agenda-item]');
    const last = items[items.length - 1];
    expect(last.dataset.kind).toBe('close');
    expect(last).toHaveTextContent(`${closingStep.name}: ${closingStep.title}`);
    const links = Array.from(last.querySelectorAll('a'));
    expect(links.map((link) => link.textContent)).toEqual(['Production readiness self-check', 'The three routes']);
    expect(links.map((link) => link.getAttribute('href'))).toEqual([SELF_CHECK_PATH, `${PATHS.whichProject}#by-route`]);
  });

  it('says under the agenda where Module 5 comes from, with the guide and the README', () => {
    const page = renderSection();
    const note = page.querySelector('[data-build-day-note="module-5"]') as HTMLElement;
    expect(note).toHaveTextContent(moduleFiveNote.text);
    const links = Array.from(note.querySelectorAll<HTMLAnchorElement>('[data-sources] a')).map((link) => link.getAttribute('href'));
    expect(links).toEqual([...new Set(moduleFiveNote.sources.map((source) => githubUrl(source)))]);
    expect(links).toHaveLength(3);
    // After the list it explains, not inside it.
    expect(note.closest('ol')).toBeNull();
    expect(note.previousElementSibling?.tagName).toBe('OL');
  });
});

describe('<BuildDaySection> the list for whoever runs the day', () => {
  it('has one line for each check, in the order of the day, with the fact of the Workshop and its source', () => {
    const page = renderSection();
    const card = page.querySelector('[data-build-day-checks]') as HTMLElement;
    expect(within(card).getByRole('heading', { level: 3 })).toHaveTextContent(dayChecksTitle);
    const lines = Array.from(card.querySelectorAll<HTMLElement>('li[data-day-check]'));
    expect(lines.map((line) => line.dataset.dayCheck)).toEqual(dayChecks.map((check) => check.id));
    lines.forEach((line, index) => {
      const check = dayChecks[index];
      expect(line.querySelector('p')).toHaveTextContent(check.title);
      expect(line).toHaveTextContent(factText(check.fact));
      const source = within(line).getByRole('link', { name: sourceName(`${check.title.toLowerCase()}, Workshop`) });
      expect(source, check.id).toHaveAttribute('href', githubUrl(check.fact.source!));
    });
  });

  it('keeps the note of a fact behind a closed disclosure, which the browser opens without script', () => {
    const page = renderSection();
    for (const check of dayChecks) {
      const line = page.querySelector(`[data-day-check="${check.id}"]`) as HTMLElement;
      const details = line.querySelector('details');
      if (!check.fact.note) {
        expect(details, check.id).toBeNull();
        continue;
      }
      expect(details?.open, check.id).toBe(false);
      expect(details, check.id).toHaveTextContent(check.fact.note);
      // A disclosure holds a paragraph, so it is not inside one.
      expect(details?.closest('p'), check.id).toBeNull();
    }
    expect(dayChecks.some((check) => check.fact.note)).toBe(true);
  });

  it('adds what the guide says of an AWS event to the line on the account', () => {
    const page = renderSection();
    const account = dayChecks.find((check) => check.id === 'account');
    const line = page.querySelector('[data-day-check="account"]') as HTMLElement;
    expect(line).toHaveTextContent(account!.also!.text);
    expect(within(line).getByRole('link', { name: sourceName(account!.also!.text) })).toHaveAttribute('href', githubUrl(account!.also!.source));
  });

  it('leads from a line to the page that has more: a plain link for a part of the Workshop page', () => {
    const page = renderSection();
    const href = (id: string) => {
      const check = dayChecks.find((entry) => entry.id === id);
      const line = page.querySelector(`[data-day-check="${id}"]`) as HTMLElement;
      return within(line).getByRole('link', { name: check?.link?.label }).getAttribute('href');
    };
    expect(href('deploy')).toBe(`${PATHS.prerequisites}#workshop`);
    expect(href('cost')).toBe(`${PATHS.costsAndCleanup}#workshop`);
    expect(href('teardown')).toBe('#teardown');
    const card = page.querySelector('[data-build-day-checks]') as HTMLElement;
    expect(card).toHaveTextContent(dayChecksNote);
    expect(within(card).getByRole('link', { name: 'At a glance' })).toHaveAttribute('href', '#at-a-glance');
  });
});

describe('<BuildDaySection> the durations', () => {
  it('gives the two durations in one sentence, each in front of its document', () => {
    const page = renderSection();
    const durations = page.querySelector('[data-build-day-durations]') as HTMLElement;
    expect(durations.textContent?.replace(/\s+/g, ' ')).toBe(
      "How long the modules take: about 3.5 to 4.5 hours with Module 5, in the Workshop's guide source for the duration in the guide (opens in new tab), and about 3 to 4 hours without it, in its README source for the duration in the README (opens in new tab). Plan the day around the longer figure, and add the breaks.",
    );
    const sources = Array.from(durations.querySelectorAll('a')).map((link) => link.getAttribute('href'));
    expect(sources).toEqual([githubUrl(buildDayDurations.guide.source!), githubUrl(buildDayDurations.readme.source!)]);
    expect(sources[0]).not.toBe(sources[1]);
  });

  it('sends a team with half a day to the tracks, on the same page', () => {
    const page = renderSection();
    const durations = page.querySelector('[data-build-day-durations]') as HTMLElement;
    const shorter = durations.nextElementSibling as HTMLElement;
    expect(shorter).toHaveTextContent(buildDayShorter.text);
    expect(within(shorter).getByRole('link', { name: buildDayShorter.link.label })).toHaveAttribute('href', '#tracks');
    // No figure of its own: the section on the tracks has what the README says of them.
    expect(shorter.textContent).not.toMatch(/\d/);
  });
});

describe('<WorkshopSections> with the build day', () => {
  it('puts the build day after the tracks, the modules and the notebooks', () => {
    const page = render(
      <MemoryRouter>
        <WorkshopSections />
      </MemoryRouter>,
    ).container;
    expect(Array.from(page.querySelectorAll('section[id]')).map((section) => section.id)).toEqual(['tracks', 'modules', 'notebooks', BUILD_DAY_ID]);
    // The link of the section to the tracks has its target on the page.
    expect(page.querySelector('#tracks')).not.toBeNull();
  });
});
