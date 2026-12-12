import { render, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it } from 'vitest';
import { adoptionRoutes, ROUTE_ROLE_LABELS, routesChooserLead, routesNote, routesNoteSources, routesServedBy } from '../../content/adoptionRoutes';
import { getProjectById, projects } from '../../content/data';
import { githubUrl } from '../../content/facts';
import { situationGroups, situations, situationsIn, situationsLead } from '../../content/situations';
import { PATHS } from '../../paths';
import { WhichProjectPage } from './WhichProjectPage';

function renderPage() {
  return render(
    <MemoryRouter>
      <WhichProjectPage />
    </MemoryRouter>,
  ).container;
}

describe('<WhichProjectPage> by situation', () => {
  it('asks every sentence once, in its two groups, between the paths and the routes', () => {
    const page = renderPage();
    const section = page.querySelector('#by-situation') as HTMLElement;
    expect(section).toHaveTextContent(situationsLead);
    expect(Array.from(section.querySelectorAll('h3')).map((heading) => heading.textContent)).toEqual(situationGroups.map((group) => group.title));
    for (const group of situationGroups) {
      const list = (section.querySelector(`#situations-${group.id}-heading`) as HTMLElement).nextElementSibling as HTMLElement;
      const entries = Array.from(list.querySelectorAll<HTMLElement>('[data-situation]'));
      expect(entries.map((entry) => entry.dataset.situation)).toEqual(situationsIn(group.id).map((situation) => situation.id));
    }
    expect(section.querySelectorAll('[data-situation]')).toHaveLength(situations.length);
    const order = ['paths', 'by-situation', 'by-route'].map((id) => page.querySelector(`#${id}`) as HTMLElement);
    expect(order[0].compareDocumentPosition(order[1])).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    expect(order[1].compareDocumentPosition(order[2])).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
  });

  it('answers each sentence in a closed disclosure that names the project in its summary', () => {
    const page = renderPage();
    for (const group of situationGroups) {
      for (const situation of situationsIn(group.id)) {
        const card = page.querySelector(`#situation-${situation.id}`) as HTMLElement;
        const details = card.querySelector('details') as HTMLDetailsElement;
        const project = getProjectById(situation.projectId);
        // Closed when the page loads; the browser opens it, with or without script.
        expect(details.open, situation.id).toBe(false);
        const summary = details.querySelector('summary') as HTMLElement;
        expect(summary).toHaveTextContent(situation.sentence);
        expect(summary).toHaveTextContent(`Start with ${project?.stageNumber}. ${project?.stageLabel}${project?.shortName}`);
        expect(card).toHaveAttribute('data-stage', project?.stage);
        expect(Array.from(details.querySelectorAll('dt')).map((term) => term.textContent)).toEqual([
          'Open',
          situation.routes.length > 1 ? 'Your routes' : 'Your route',
          'First step',
          'Then',
          'Good to know',
        ]);
        expect(within(details).getByRole('link', { name: project?.name, hidden: true })).toHaveAttribute('href', situation.path.startRoute);
        expect(details).toHaveTextContent(situation.firstStep.text);
        expect(details).toHaveTextContent(situation.then.text);
        expect(details).toHaveTextContent(`${situation.factLabel}:`);
      }
    }
  });

  it('links a situation to the cards of its routes on this page', () => {
    const page = renderPage();
    for (const group of situationGroups) {
      for (const situation of situationsIn(group.id)) {
        const details = page.querySelector(`[data-situation="${situation.id}"]`) as HTMLElement;
        const links = Array.from(details.querySelectorAll('a[href^="#route-"]')).map((link) => link.getAttribute('href'));
        expect(links, situation.id).toEqual(situation.routes.map((route) => `#route-${route.id}`));
      }
    }
  });
});

describe('<WhichProjectPage> by route', () => {
  it('shows the three routes as cards that can be linked to, with the detail', () => {
    const page = renderPage();
    const section = page.querySelector('#by-route') as HTMLElement;
    expect(section).toHaveTextContent(routesChooserLead);
    const cards = Array.from(section.querySelectorAll<HTMLElement>('[data-route-card]'));
    expect(cards.map((card) => card.id)).toEqual(adoptionRoutes.map((route) => `route-${route.id}`));
    cards.forEach((card, index) => {
      expect(card).toHaveTextContent(adoptionRoutes[index].fits);
      expect(card).toHaveTextContent('Try it hands-on');
    });
    expect(within(section).getByRole('link', { name: 'Compare the routes' })).toHaveAttribute('href', `${PATHS.conceptsCapabilityContracts}#routes`);
  });

  it('says whose reading the routes are, with the repository lines behind it', () => {
    const page = renderPage();
    const section = page.querySelector('#by-route') as HTMLElement;
    expect(section).toHaveTextContent(routesNote);
    for (const source of routesNoteSources) {
      expect(section.querySelector(`a[href="${githubUrl(source)}"]`), source.quote).not.toBeNull();
    }
  });

  it('names in the comparison the routes each project is on, with its role, as links to the cards', () => {
    const page = renderPage();
    for (const project of projects) {
      const lists = Array.from(page.querySelectorAll<HTMLElement>(`[data-routes-served="${project.id}"]`));
      // Once in the table for wide windows, once in the cards for narrow ones.
      expect(lists, project.id).toHaveLength(2);
      for (const list of lists) {
        const items = Array.from(list.querySelectorAll('li'));
        const served = routesServedBy(project.id);
        expect(items.map((item) => item.querySelector('a')?.getAttribute('href'))).toEqual(served.map(({ route }) => `#route-${route.id}`));
        items.forEach((item, index) => {
          const { route, role } = served[index];
          expect(item).toHaveTextContent(`${route.number}. ${route.shortName}`);
          expect(item).toHaveTextContent(`(${ROUTE_ROLE_LABELS[role]})`);
        });
      }
    }
  });
});

describe('<WhichProjectPage> links', () => {
  it('has a target on the page for every link that stays on it', () => {
    const page = renderPage();
    const fragments = Array.from(page.querySelectorAll('a[href^="#"]'), (link) => (link.getAttribute('href') ?? '').slice(1)).filter(Boolean);
    expect(fragments.length).toBeGreaterThan(situations.length);
    const missing = [...new Set(fragments)].filter((fragment) => !page.querySelector(`[id="${fragment}"]`));
    expect(missing).toEqual([]);
  });

  it('gives every card and every section of the two new parts an id of its own', () => {
    const page = renderPage();
    const ids = Array.from(page.querySelectorAll('[id]'), (element) => element.id);
    const repeated = ids.filter((id, index) => ids.indexOf(id) !== index);
    expect(repeated).toEqual([]);
  });
});
