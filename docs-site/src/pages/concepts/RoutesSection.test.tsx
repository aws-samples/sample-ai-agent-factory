import { render, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it } from 'vitest';
import {
  adoptionRoutes,
  listPhrase,
  ROUTE_OWNER_LABELS,
  routeCells,
  routesLadder,
  routesLead,
  routesNote,
  routesNoteSources,
} from '../../content/adoptionRoutes';
import { capabilities, getProjectById } from '../../content/data';
import { githubUrl } from '../../content/facts';
import { POSTURE_LABELS } from '../../content/matrix';
import { projectPath } from '../../paths';
import { RoutesSection } from './RoutesSection';

function renderSection() {
  const { container } = render(
    <MemoryRouter>
      <RoutesSection />
    </MemoryRouter>,
  );
  return container.querySelector('#routes') as HTMLElement;
}

describe('<RoutesSection>', () => {
  it('is one section with a card per route, a table and a ladder, each under its own heading', () => {
    const section = renderSection();
    expect(within(section).getByRole('heading', { level: 2 })).toHaveTextContent('Three routes to the same contracts');
    expect(section).toHaveTextContent(routesLead);
    expect(Array.from(section.querySelectorAll('h3')).map((heading) => heading.textContent)).toEqual([
      ...adoptionRoutes.map((route) => route.name),
      'Who runs each capability',
      routesLadder.title,
    ]);
    // No tabs: every route is in the page at once.
    expect(section.querySelectorAll('[role="tab"], [role="tablist"], [role="tabpanel"]')).toHaveLength(0);
  });

  it.each(adoptionRoutes.map((route) => [route.id, route] as const))(
    '%s: the card can be linked to and says what the sample runs and what stays with the reader',
    (_id, route) => {
      const section = renderSection();
      const card = section.querySelector(`#route-${route.id}`) as HTMLElement;
      expect(card).toHaveAttribute('data-route', route.id);
      expect(card).toHaveTextContent(route.fits);
      expect(card).toHaveTextContent(route.start.text);
      expect(card).toHaveTextContent(route.practice.text);
      const cells = routeCells(route);
      const names = (owner: 'sample' | 'reader') => cells.filter((cell) => cell.owner === owner).map((cell) => cell.capabilityName);
      const inSample = card.querySelector('[data-route-in-sample]') as HTMLElement;
      const yours = card.querySelector('[data-route-yours]') as HTMLElement;
      expect(inSample).toHaveTextContent(listPhrase(names('sample')));
      expect(yours).toHaveTextContent(names('reader').length > 0 ? listPhrase(names('reader')) : 'None. The sample implements every capability.');
      // The two lists hold every capability, each once.
      expect(names('sample').length + names('reader').length).toBe(capabilities.length);
      const start = getProjectById(route.start.projectId);
      expect(within(card).getAllByRole('link', { name: start?.shortName })[0]).toHaveAttribute('href', projectPath(route.start.projectId));
      for (const source of [...route.start.sources, ...route.practice.sources, ...route.beside.flatMap((entry) => entry.sources)]) {
        expect(card.querySelector(`a[href="${githubUrl(source)}"]`), source.quote).not.toBeNull();
      }
    },
  );

  it('fills the table from the capability matrix: one row per capability, one cell per route', () => {
    const section = renderSection();
    const table = section.querySelector('[data-route-table]') as HTMLElement;
    expect(within(table).getAllByRole('columnheader').map((header) => header.textContent)).toEqual([
      'Capability',
      ...adoptionRoutes.map((route) => `${route.number}. ${route.shortName}`),
      'Contract on every route',
    ]);
    const rows = Array.from(table.querySelectorAll('tbody tr'));
    expect(rows).toHaveLength(capabilities.length);
    rows.forEach((row, index) => {
      const capability = capabilities[index];
      const header = row.querySelector('th[scope="row"]') as HTMLElement;
      expect(header).toHaveTextContent(capability.name);
      expect(header.querySelector('a')).toHaveAttribute('href', `#matrix-${capability.id}`);
      const cells = Array.from(row.querySelectorAll<HTMLElement>('td[data-owner]'));
      expect(cells).toHaveLength(adoptionRoutes.length);
      cells.forEach((cell, column) => {
        const route = adoptionRoutes[column];
        const expected = routeCells(route)[index];
        expect(cell.dataset.capability).toBe(capability.id);
        expect(cell.dataset.owner, `${capability.id} on ${route.id}`).toBe(expected.owner);
        if (expected.owner === 'sample') {
          expect(cell).toHaveTextContent(getProjectById(route.start.projectId)?.shortName ?? '');
          // The posture is the one the project has in the capability matrix, in words.
          expect(cell).toHaveTextContent(POSTURE_LABELS[expected.cell.posture].label);
        } else {
          expect(cell.textContent).toBe(ROUTE_OWNER_LABELS.reader);
        }
      });
      // What any implementation has to preserve, whoever runs it: the same sentence on every route.
      expect(capability.contractNote, capability.id).toBeTruthy();
      expect(row.querySelector('td:last-child')?.textContent).toBe(capability.contractNote);
    });
  });

  it('links the columns of the table to the cards above it', () => {
    const section = renderSection();
    const table = section.querySelector('[data-route-table]') as HTMLElement;
    for (const route of adoptionRoutes) {
      const link = table.querySelector(`thead a[href="#route-${route.id}"]`);
      expect(link, route.id).not.toBeNull();
      expect(section.querySelector(`#route-${route.id}`), route.id).not.toBeNull();
    }
  });

  it('ends with one step further from each route, and with whose reading the routes are', () => {
    const section = renderSection();
    const steps = Array.from(section.querySelectorAll<HTMLElement>('[data-route-next]'));
    expect(steps.map((step) => step.dataset.routeNext)).toEqual(adoptionRoutes.map((route) => route.id));
    steps.forEach((step, index) => {
      const route = adoptionRoutes[index];
      expect(step).toHaveTextContent(`From route ${route.number}`);
      expect(step).toHaveTextContent(route.next.text);
      expect(within(step).getByRole('link', { name: getProjectById(route.next.projectId)?.shortName })).toHaveAttribute(
        'href',
        projectPath(route.next.projectId),
      );
    });
    expect(section).toHaveTextContent(routesNote);
    for (const source of routesNoteSources) {
      expect(section.querySelector(`a[href="${githubUrl(source)}"]`), source.quote).not.toBeNull();
    }
    expect(within(section).getByRole('link', { name: 'Replacing an implementation' })).toHaveAttribute('href', '#replacing');
  });
});
