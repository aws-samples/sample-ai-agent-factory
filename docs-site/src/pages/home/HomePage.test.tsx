import { render, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it } from 'vitest';
import { projects } from '../../content/data';
import { fitsWhen } from '../../content/platformPicture';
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
