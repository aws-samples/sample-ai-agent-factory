import { render, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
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
} from '../../content/adoptWays';
import { projects } from '../../content/data';
import { githubUrl } from '../../content/facts';
import { ADOPT_ID, ADOPT_PHASES_ID, BRIEF_PATH, BUILD_DAY_PATH } from '../../paths';
import { AdoptWaysSection } from './AdoptWays';
import { StartPage } from './StartPage';

function renderSection() {
  return render(
    <MemoryRouter>
      <AdoptWaysSection />
    </MemoryRouter>,
  ).container;
}

function renderPage() {
  return render(
    <MemoryRouter>
      <StartPage />
    </MemoryRouter>,
  ).container;
}

describe('<AdoptWaysSection> the four ways', () => {
  it('is a section with its title, its lead and one card for each way, in order', () => {
    const page = renderSection();
    const section = page.querySelector(`section#${ADOPT_ID}`) as HTMLElement;
    expect(within(section).getByRole('heading', { level: 2 })).toHaveTextContent(adoptTitle);
    expect(section).toHaveTextContent(adoptLead);
    const cards = Array.from(section.querySelectorAll<HTMLElement>('li[data-adopt-way]'));
    expect(cards.map((card) => card.dataset.adoptWay)).toEqual(adoptWays.map((way) => way.id));
    cards.forEach((card, index) => {
      const way = adoptWays[index];
      expect(within(card).getByRole('heading', { level: 3 })).toHaveTextContent(way.title);
      expect(card).toHaveTextContent(way.text);
      // The icon is for the eye only.
      expect(card.querySelector('svg')?.closest('[aria-hidden="true"]')).not.toBeNull();
    });
  });

  it('ends each card with one link: inside this page for the phases, to another page for the rest', () => {
    const page = renderSection();
    const link = (id: string) => {
      const card = page.querySelector(`[data-adopt-way="${id}"]`) as HTMLElement;
      const way = adoptWays.find((entry) => entry.id === id);
      return within(card).getByRole('link', { name: way?.link.label });
    };
    expect(link('own')).toHaveAttribute('href', '#first');
    expect(link('partner')).toHaveAttribute('href', `#${ADOPT_PHASES_ID}`);
    expect(link('workshop')).toHaveAttribute('href', BUILD_DAY_PATH);
    expect(link('aws-team')).toHaveAttribute('href', BRIEF_PATH);
  });

  it('links the repository line under a way that the repository documents, and none under the partner', () => {
    const page = renderSection();
    for (const way of adoptWays) {
      const card = page.querySelector(`[data-adopt-way="${way.id}"]`) as HTMLElement;
      const sources = Array.from(card.querySelectorAll<HTMLAnchorElement>('p a'));
      expect(
        sources.map((source) => source.getAttribute('href')),
        way.id,
      ).toEqual(way.sources.map((source) => githubUrl(source)));
      for (const source of sources) expect(source).toHaveTextContent(`source for ${way.title}`);
    }
    expect(adoptWays.find((way) => way.id === 'partner')?.sources).toEqual([]);
  });

  it('says under the cards whose proposal the four ways are', () => {
    const page = renderSection();
    const cards = page.querySelector('ul:has([data-adopt-way])') as HTMLElement;
    expect(cards.nextElementSibling).toHaveTextContent(adoptNote);
    expect(cards.nextElementSibling?.tagName).toBe('P');
  });
});

describe('<AdoptWaysSection> the five phases', () => {
  it('is a part of the section with an address of its own, named by its heading', () => {
    const page = renderSection();
    const phases = page.querySelector(`section#${ADOPT_PHASES_ID}`) as HTMLElement;
    expect(phases.closest(`#${ADOPT_ID}`)).not.toBeNull();
    expect(phases).toHaveAccessibleName(adoptPhasesTitle);
    expect(within(phases).getByRole('heading', { level: 3, name: adoptPhasesTitle })).toBeInTheDocument();
    expect(phases).toHaveTextContent(adoptPhasesLead);
  });

  it('numbers the phases in order: what is done, when it counts as done, and where the site says more', () => {
    const page = renderSection();
    const list = page.querySelector('ol[data-adopt-phases]') as HTMLElement;
    const items = Array.from(list.querySelectorAll<HTMLElement>('li[data-adopt-phase]'));
    expect(items.map((item) => item.dataset.adoptPhase)).toEqual(adoptPhases.map((phase) => phase.id));
    items.forEach((item, index) => {
      const phase = adoptPhases[index];
      expect(item).toHaveTextContent(phase.title);
      expect(item).toHaveTextContent(phase.work);
      const done = item.querySelector('p:has(strong)') as HTMLElement;
      expect(done).toHaveTextContent(`${ADOPT_DONE_LABEL} ${phase.done}`);
      expect(done.querySelector('strong')).toHaveTextContent(ADOPT_DONE_LABEL);
      const links = Array.from(item.querySelectorAll<HTMLAnchorElement>('ul a'));
      expect(links.map((link) => link.textContent)).toEqual(phase.links.map((link) => link.label));
      // Every one of them is on another page, so it is a link of the router with its whole address.
      expect(links.map((link) => link.getAttribute('href'))).toEqual(phase.links.map((link) => link.to));
    });
  });

  it('names no project in a phase: the phases hold on every route', () => {
    const page = renderSection();
    const phases = page.querySelector(`#${ADOPT_PHASES_ID}`) as HTMLElement;
    const steps = Array.from(phases.querySelectorAll('li[data-adopt-phase] > :not(ul)')).map((element) => element.textContent ?? '');
    for (const project of projects) {
      for (const step of steps) expect(step).not.toContain(project.shortName);
    }
  });
});

describe('<StartPage> with the four ways', () => {
  it('keeps the first minutes first, then the four ways, then support', () => {
    const page = renderPage();
    const ids = Array.from(page.querySelectorAll('section[id]')).map((section) => section.id);
    expect(ids).toEqual(['first', ...projects.map((project) => project.id), ADOPT_ID, ADOPT_PHASES_ID, 'support']);
  });

  it('points a team from the first minutes to the four ways, with a plain link inside the page', () => {
    const page = renderPage();
    const first = page.querySelector('#first') as HTMLElement;
    const link = within(first).getByRole('link', { name: 'four ways to adopt' });
    expect(link).toHaveAttribute('href', `#${ADOPT_ID}`);
  });
});
