import { render, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it } from 'vitest';
import { personas, projects } from '../../content/data';
import { blob } from '../../content/links';
import { fitsWhen } from '../../content/platformPicture';
import { BRIEF_PATH, PATHS, SELF_CHECK_PATH } from '../../paths';
import { HomePage } from './HomePage';

function renderHome() {
  return render(
    <MemoryRouter>
      <HomePage />
    </MemoryRouter>,
  ).container;
}

describe('<HomePage> project tiles', () => {
  it('ends every tile with the situation the project fits, as a fact without a source link', () => {
    const home = renderHome();
    const tiles = Array.from(home.querySelectorAll<HTMLElement>('[aria-labelledby="tiles-heading"] li[data-card]'));
    expect(tiles).toHaveLength(projects.length);
    tiles.forEach((tile, index) => {
      const project = projects[index];
      expect(within(tile).getByRole('heading', { level: 3 })).toHaveTextContent(project.name);
      const stats = Array.from(tile.querySelectorAll<HTMLElement>('[data-stat-tile]'));
      expect(stats.map((stat) => stat.querySelector('dt')?.textContent)).toEqual([
        'Validated regions',
        'First deploy',
        'Cost',
        'Fits when',
      ]);
      const fits = stats[3];
      expect(fits.querySelector('dd')).toHaveTextContent(fitsWhen[project.id]);
      // The line is this site's reading of the project, so nothing claims a source for it.
      expect(fits.querySelectorAll('a')).toHaveLength(0);
      expect(fits.querySelectorAll('details')).toHaveLength(0);
    });
  });
});

describe('<HomePage> roles', () => {
  it('offers, under the role cards, the way in by situation', () => {
    const home = renderHome();
    const roles = home.querySelector('[aria-labelledby="personas-heading"]') as HTMLElement;
    const cards = roles.querySelectorAll('li[data-card]');
    expect(cards).toHaveLength(personas.length);
    const link = within(roles).getByRole('link', { name: 'Start from your situation instead' });
    expect(link).toHaveAttribute('href', `${PATHS.whichProject}#by-situation`);
    // After the cards, so a reader who found a role is not sent away from it.
    expect(cards[cards.length - 1].compareDocumentPosition(link)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
  });

  it('shows six roles, each with an icon for the eye only and one link, and ends with whoever decides', () => {
    const home = renderHome();
    const roles = home.querySelector('[aria-labelledby="personas-heading"]') as HTMLElement;
    const cards = Array.from(roles.querySelectorAll<HTMLElement>('li[data-card]'));
    expect(cards).toHaveLength(6);
    cards.forEach((card, index) => {
      const persona = personas[index];
      expect(within(card).getByRole('heading', { level: 3 })).toHaveTextContent(persona.role);
      expect(card).toHaveTextContent(persona.text);
      // An icon the page does not know would leave the card without one.
      expect(card.querySelector('span[aria-hidden="true"] > svg'), persona.role).not.toBeNull();
      const links = within(card).getAllByRole('link');
      expect(links).toHaveLength(1);
      expect(links[0]).toHaveTextContent(persona.linkLabel);
      expect(links[0]).toHaveAttribute('href', persona.to);
    });
    const last = cards[cards.length - 1];
    expect(within(last).getByRole('heading', { level: 3 })).toHaveTextContent('Business sponsor');
    expect(within(last).getByRole('link', { name: 'Start with the brief' })).toHaveAttribute('href', BRIEF_PATH);
  });
});

describe('<HomePage> shared capabilities', () => {
  it('shows the capabilities by project and by route, with one stack', () => {
    const home = renderHome();
    const band = home.querySelector('[aria-labelledby="capabilities-heading"]') as HTMLElement;
    expect(band.querySelectorAll('[data-capability-views]')).toHaveLength(1);
    expect(band.querySelectorAll('[data-capability-stack]')).toHaveLength(1);
    expect(band.querySelectorAll('[data-view="route"] [data-route-card]')).toHaveLength(3);
  });
});

describe('<HomePage> before you deploy', () => {
  it('ends the notice with four links: the costs, the support envelope, the self-check and the license', () => {
    const home = renderHome();
    const notice = within(home).getByRole('note', { name: 'Real resources, real costs' });
    const links = within(notice).getAllByRole('link');
    expect(links.map((link) => link.textContent)).toEqual([
      'Costs and cleanup',
      'Support envelope',
      'Production readiness self-check',
      'License (opens in new tab)',
    ]);
    expect(links.map((link) => link.getAttribute('href'))).toEqual([
      PATHS.costsAndCleanup,
      PATHS.referenceSupportEnvelope,
      SELF_CHECK_PATH,
      blob('LICENSE'),
    ]);
    // The self-check is a part of the Security page, so the link names the part.
    expect(SELF_CHECK_PATH.startsWith(`${PATHS.referenceSecurity}#`)).toBe(true);
  });
});
