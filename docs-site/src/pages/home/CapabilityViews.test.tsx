import { render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it } from 'vitest';
import { adoptionRoutes, routesChooserLead } from '../../content/adoptionRoutes';
import { PATHS } from '../../paths';
import { CapabilityViews } from './CapabilityViews';

function renderViews() {
  return render(
    <MemoryRouter>
      <CapabilityViews />
    </MemoryRouter>,
  ).container;
}

describe('<CapabilityViews>', () => {
  it('offers the two views as one group of radio buttons, by project first', () => {
    renderViews();
    const group = screen.getByRole('group', { name: 'Show the shared capabilities' });
    const options = within(group).getAllByRole('radio') as HTMLInputElement[];
    expect(options.map((option) => option.value)).toEqual(['project', 'route']);
    expect(options.map((option) => option.checked)).toEqual([true, false]);
    // One name, so the browser keeps one of the two checked and the arrow keys move between them.
    expect(new Set(options.map((option) => option.name))).toEqual(new Set(['capability-view']));
    expect(within(group).getByRole('radio', { name: 'By project' })).toBe(options[0]);
    expect(within(group).getByRole('radio', { name: 'By route' })).toBe(options[1]);
  });

  it('keeps each option straight before its label, where the stylesheet looks for it', () => {
    const container = renderViews();
    for (const input of Array.from(container.querySelectorAll<HTMLInputElement>('input[type="radio"]'))) {
      const label = input.nextElementSibling as HTMLLabelElement;
      expect(label.tagName).toBe('LABEL');
      expect(label.htmlFor).toBe(input.id);
      // Hidden from sight, not from the keyboard or from assistive technology.
      expect(input).toHaveClass('visually-hidden');
      expect(input).not.toHaveAttribute('hidden');
    }
  });

  it('puts both views in the page, the stack by project and the three routes beside it', () => {
    const container = renderViews();
    const views = Array.from(container.querySelectorAll<HTMLElement>('[data-capability-views] > [data-view]'));
    expect(views.map((view) => view.dataset.view)).toEqual(['project', 'route']);
    const [byProject, byRoute] = views;
    expect(byProject.querySelectorAll('[data-capability-stack]')).toHaveLength(1);
    expect(byRoute.querySelector('[data-capability-stack]')).toBeNull();
    expect(byRoute).toHaveTextContent(routesChooserLead);
    const cards = Array.from(byRoute.querySelectorAll<HTMLElement>('[data-route-card]'));
    expect(cards.map((card) => card.dataset.routeCard)).toEqual(adoptionRoutes.map((route) => route.id));
  });

  it('leaves the counts of the stack as they are: the route view adds no dot, sentence or matrix link', () => {
    const container = renderViews();
    const stacks = container.querySelectorAll('[data-capability-stack]');
    expect(stacks).toHaveLength(1);
    expect(stacks[0].querySelectorAll('[data-fill]')).toHaveLength(40);
    expect(stacks[0].querySelectorAll('[data-posture-text]')).toHaveLength(10);
    expect(stacks[0].querySelectorAll('a[href*="#matrix-"]')).toHaveLength(10);
    const byRoute = container.querySelector('[data-view="route"]') as HTMLElement;
    expect(byRoute.querySelectorAll('[data-fill], [data-posture-text], a[href*="#matrix-"]')).toHaveLength(0);
  });

  it('links each route to its card on the comparison page, and the three to their comparison', () => {
    const container = renderViews();
    const byRoute = container.querySelector('[data-view="route"]') as HTMLElement;
    for (const route of adoptionRoutes) {
      expect(within(byRoute).getByRole('link', { name: `Route ${route.number} in detail` })).toHaveAttribute(
        'href',
        `${PATHS.whichProject}#route-${route.id}`,
      );
    }
    expect(within(byRoute).getByRole('link', { name: 'Compare who runs each capability on the three routes' })).toHaveAttribute(
      'href',
      `${PATHS.conceptsCapabilityContracts}#routes`,
    );
  });
});
