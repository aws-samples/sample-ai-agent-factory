import { render, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { adoptionRoutes, routeCell, ROUTE_OWNER_LABELS } from '../content/adoptionRoutes';
import { CAPABILITY_LAYERS } from '../content/capabilityLayers';
import { capabilities, getProjectById } from '../content/data';
import { RouteLayers, RouteLegend } from './RouteLayers';

const ROUTES = adoptionRoutes.map((route) => [route.id, route] as const);

describe('<RouteLayers>', () => {
  it.each(ROUTES)('%s: shows the five layers of the Home stack, with every capability once', (_id, route) => {
    const { container } = render(<RouteLayers route={route} />);
    const list = container.querySelector(`[data-route-layers="${route.id}"]`) as HTMLElement;
    expect(list.tagName).toBe('DL');
    expect(Array.from(list.querySelectorAll('dt')).map((term) => term.textContent)).toEqual(CAPABILITY_LAYERS.map((layer) => layer.name));
    const shown = Array.from(list.querySelectorAll<HTMLElement>('[data-capability]')).map((item) => item.dataset.capability);
    expect(shown).toEqual(CAPABILITY_LAYERS.flatMap((layer) => layer.capabilityIds));
    expect([...shown].sort()).toEqual(capabilities.map((capability) => capability.id).sort());
  });

  it.each(ROUTES)('%s: marks each capability by who runs it, as the capability matrix says', (_id, route) => {
    const { container } = render(<RouteLayers route={route} />);
    const project = getProjectById(route.start.projectId);
    for (const item of Array.from(container.querySelectorAll<HTMLElement>('[data-capability]'))) {
      const cell = routeCell(route, item.dataset.capability ?? '');
      expect(item.dataset.owner, cell.capabilityId).toBe(cell.owner);
      // The mark is decorative. The words after the name say the same thing to a reader who cannot see it.
      const mark = item.querySelector('[data-owner]') as HTMLElement;
      expect(mark).toHaveAttribute('aria-hidden', 'true');
      expect(mark.dataset.owner).toBe(cell.owner);
      expect(item).toHaveTextContent(
        cell.owner === 'sample' ? `${cell.capabilityName}: in the sample, ${project?.shortName}` : `${cell.capabilityName}: you run it`,
      );
      expect(item.querySelector('.visually-hidden')).not.toBeNull();
    }
  });

  it('holds no link: the page around it links to the comparison', () => {
    for (const route of adoptionRoutes) {
      const { container, unmount } = render(<RouteLayers route={route} />);
      expect(container.querySelectorAll('a')).toHaveLength(0);
      unmount();
    }
  });

  it.each(ROUTES)('%s: takes the stage colour of the project the route starts with', (_id, route) => {
    const { container } = render(<RouteLayers route={route} />);
    expect(container.querySelector('[data-route-layers]')).toHaveAttribute('data-stage', getProjectById(route.start.projectId)?.stage);
  });
});

describe('<RouteLegend>', () => {
  it.each(ROUTES)('%s: explains the two marks and names the sample', (_id, route) => {
    render(<RouteLegend route={route} />);
    const legend = screen.getByRole('list', { name: `Legend of route ${route.number}` });
    const items = within(legend).getAllByRole('listitem');
    expect(items.map((item) => item.textContent)).toEqual([
      `${ROUTE_OWNER_LABELS.sample}: ${getProjectById(route.start.projectId)?.shortName}`,
      ROUTE_OWNER_LABELS.reader,
    ]);
    expect(items.map((item) => (item.querySelector('[data-owner]') as HTMLElement).dataset.owner)).toEqual(['sample', 'reader']);
  });
});
