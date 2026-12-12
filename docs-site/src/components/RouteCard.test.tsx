import { render, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it } from 'vitest';
import { adoptionRoutes, modulesPhrase, type AdoptionRoute } from '../content/adoptionRoutes';
import { getProjectById } from '../content/data';
import { githubUrl } from '../content/facts';
import { projectPath } from '../paths';
import { RouteCard, type RouteCardProps } from './RouteCard';

const ROUTES = adoptionRoutes.map((route) => [route.id, route] as const);

function renderCard(route: AdoptionRoute, props: Omit<RouteCardProps, 'route'> = {}) {
  const { container } = render(
    <MemoryRouter>
      <ul>
        <RouteCard route={route} {...props} />
      </ul>
    </MemoryRouter>,
  );
  return container.querySelector(`[data-route-card="${route.id}"]`) as HTMLElement;
}

describe('<RouteCard>', () => {
  it.each(ROUTES)('%s: names the route, the project to start with and who runs each capability', (_id, route) => {
    const card = renderCard(route);
    const start = getProjectById(route.start.projectId);
    expect(card.tagName).toBe('LI');
    expect(card).toHaveAttribute('data-stage', start?.stage);
    expect(card).toHaveTextContent(`Route ${route.number}`);
    expect(within(card).getByRole('heading', { level: 3 })).toHaveTextContent(route.name);
    expect(within(card).getByRole('link', { name: start?.shortName })).toHaveAttribute('href', projectPath(route.start.projectId));
    expect(card.querySelectorAll('[data-route-layers] [data-capability]')).toHaveLength(10);
    // The legend explains the two marks before the layers use them.
    const legend = within(card).getByRole('list', { name: `Legend of route ${route.number}` });
    const layers = card.querySelector('[data-route-layers]') as HTMLElement;
    expect(legend.compareDocumentPosition(layers)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
  });

  it.each(ROUTES)('%s: the short card links to the card that says more, and says nothing more itself', (_id, route) => {
    const card = renderCard(route, { moreTo: `/start/which-project/#route-${route.id}` });
    expect(within(card).getByRole('link', { name: `Route ${route.number} in detail` })).toHaveAttribute(
      'href',
      `/start/which-project/#route-${route.id}`,
    );
    expect(card).not.toHaveTextContent(route.fits);
    expect(card).not.toHaveTextContent('Try it hands-on');
    expect(card).not.toHaveAttribute('id');
  });

  it.each(ROUTES)('%s: the card with the detail says when the route fits and where to try it, with a source', (_id, route) => {
    const card = renderCard(route, { id: `route-${route.id}`, detail: true });
    const practice = getProjectById(route.practice.projectId);
    expect(card).toHaveAttribute('id', `route-${route.id}`);
    expect(card).toHaveTextContent(route.fits);
    expect(card).toHaveTextContent(`Try it hands-on: ${practice?.shortName}, ${modulesPhrase(route.practice.modules)}.`);
    expect(within(card).getByRole('link', { name: practice?.shortName })).toHaveAttribute('href', projectPath(route.practice.projectId));
    const first = route.practice.sources[0];
    expect(first).toBeDefined();
    if (first) expect(card.querySelector(`a[href="${githubUrl(first)}"]`)).not.toBeNull();
    expect(within(card).queryByRole('link', { name: /in detail/ })).toBeNull();
  });

  it('says how many lines it has, so that cards side by side can share their rows', () => {
    const route = adoptionRoutes[0];
    const variants: Omit<RouteCardProps, 'route'>[] = [
      {},
      { moreTo: '/start/which-project/#route' },
      { detail: true },
      { detail: true, moreTo: '/start/which-project/#route' },
    ];
    const counts = variants.map((props) => {
      const card = renderCard(route, props);
      // The stylesheet spans the card over this many rows of its list: one for each child.
      expect(card.dataset.rows).toBe(String(card.children.length));
      return card.children.length;
    });
    // The counts the stylesheet has a rule for.
    expect(counts).toEqual([5, 6, 7, 8]);
  });
});
