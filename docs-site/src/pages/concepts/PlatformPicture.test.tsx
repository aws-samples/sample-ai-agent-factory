import { render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it } from 'vitest';
import { capabilities } from '../../content/data';
import { picture, pictureUses } from '../../content/platformPicture';
import { PATHS } from '../../paths';
import { PlatformPicture } from './PlatformPicture';

function renderPicture() {
  render(
    <MemoryRouter>
      <PlatformPicture />
    </MemoryRouter>,
  );
  return document.querySelector('[data-platform-picture]') as HTMLElement;
}

function capabilityName(id: string): string {
  const capability = capabilities.find((entry) => entry.id === id);
  if (!capability) throw new Error(`unknown capability ${id}`);
  return capability.name;
}

describe('<PlatformPicture>', () => {
  it('draws the three uses in order, each a list item with its own heading', () => {
    const figure = renderPicture();
    const uses = Array.from(figure.querySelectorAll<HTMLElement>('[data-use]'));
    expect(uses.map((use) => use.dataset.use)).toEqual(['software', 'employees', 'processes']);
    uses.forEach((use, index) => {
      const copy = pictureUses[index];
      expect(use.tagName).toBe('LI');
      expect(within(use).getByRole('heading', { level: 3 })).toHaveTextContent(copy.agents);
      expect(use).toHaveTextContent(copy.title);
      expect(use).toHaveTextContent(copy.text);
    });
  });

  it('names what each use needs from the platform as the capability matrix names it', () => {
    const figure = renderPicture();
    for (const use of pictureUses) {
      const card = figure.querySelector(`[data-use="${use.id}"]`) as HTMLElement;
      const needs = within(card).getByRole('list', { name: 'Needs from the platform:' });
      expect(within(needs).getAllByRole('listitem').map((item) => item.textContent)).toEqual(
        use.needs.map(capabilityName),
      );
    }
  });

  it('marks the platform, and nothing else, as this repository and links it to the contracts', () => {
    const figure = renderPicture();
    const platform = figure.querySelector('[data-picture-platform]') as HTMLElement;
    expect(within(platform).getByRole('heading', { level: 3 })).toHaveTextContent(picture.platform.title);
    expect(platform).toHaveTextContent(picture.platform.kicker);
    expect(platform).toHaveTextContent(picture.platform.text);
    expect(platform).toHaveTextContent(picture.platform.here);
    expect(figure.textContent?.split(picture.platform.here)).toHaveLength(2);
    expect(within(platform).getByRole('link', { name: 'The capability contracts' })).toHaveAttribute(
      'href',
      PATHS.conceptsCapabilityContracts,
    );
  });

  it('has one heading per use and one for the platform, and no other', () => {
    renderPicture();
    expect(screen.getAllByRole('heading').map((heading) => heading.textContent)).toEqual([
      ...pictureUses.map((use) => use.agents),
      picture.platform.title,
    ]);
  });

  it('frames everything with security, puts data under the platform and says whose reading it is', () => {
    const figure = renderPicture();
    expect(figure).toHaveTextContent(picture.security.label);
    expect(figure).toHaveTextContent(picture.security.text);
    expect(figure).toHaveTextContent(picture.data.label);
    expect(figure).toHaveTextContent(`${picture.data.text} ${picture.data.inSamples}`);
    expect(figure).toHaveTextContent(picture.caption);
    // Order on the page is the order of the picture: uses, platform, data, caption.
    const text = figure.textContent ?? '';
    const positions = [pictureUses[2].text, picture.platform.title, picture.data.label, picture.caption].map((part) =>
      text.indexOf(part),
    );
    expect(positions.every((position) => position >= 0)).toBe(true);
    expect([...positions].sort((a, b) => a - b)).toEqual(positions);
  });

  it('hides its decoration from assistive technology', () => {
    const figure = renderPicture();
    for (const icon of figure.querySelectorAll('svg')) expect(icon).toHaveAttribute('aria-hidden', 'true');
    const joins = Array.from(figure.querySelectorAll('[aria-hidden="true"]')).filter((node) => node.tagName === 'DIV');
    expect(joins).toHaveLength(1);
    expect(joins[0].querySelectorAll('span')).toHaveLength(pictureUses.length);
  });
});
