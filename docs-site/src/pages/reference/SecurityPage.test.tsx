import { act, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it } from 'vitest';
import { securityMatrix } from '../../content/matrix';
import { readinessTitle } from '../../content/readiness';
import { SELF_CHECK_ID, SELF_CHECK_PATH } from '../../paths';
import { clearTicked } from './readinessStore';
import { SecurityPage } from './SecurityPage';

function renderPage() {
  return render(
    <MemoryRouter>
      <SecurityPage />
    </MemoryRouter>,
  ).container;
}

afterEach(() => {
  act(() => clearTicked());
});

describe('<SecurityPage> controls', () => {
  it('offers the controls by project first and by layer second, as one group of radio buttons', () => {
    const container = renderPage();
    const section = container.querySelector('section#controls') as HTMLElement;
    expect(within(section).getByRole('heading', { level: 2 })).toHaveTextContent('Security controls');
    const group = within(section).getByRole('group', { name: 'Show the security controls' });
    const options = within(group).getAllByRole('radio') as HTMLInputElement[];
    expect(options.map((option) => option.value)).toEqual(['project', 'layer']);
    expect(options.map((option) => option.checked)).toEqual([true, false]);
    expect(new Set(options.map((option) => option.name))).toEqual(new Set(['security-view']));
    expect(within(group).getByRole('radio', { name: 'By project' })).toBe(options[0]);
    expect(within(group).getByRole('radio', { name: 'By layer' })).toBe(options[1]);
  });

  it('keeps the table as the first view and puts the layers beside it', () => {
    const container = renderPage();
    const views = Array.from(container.querySelectorAll<HTMLElement>('[data-security-views] > [data-view]'));
    expect(views.map((view) => view.dataset.view)).toEqual(['project', 'layer']);
    const [byProject, byLayer] = views;
    expect(byProject.querySelectorAll('table')).toHaveLength(1);
    expect(byProject.querySelector('[data-security-layers]')).toBeNull();
    expect(byLayer.querySelectorAll('[data-security-layers]')).toHaveLength(1);
    expect(byLayer.querySelector('table')).toBeNull();
    // A link from another page lands on a row of the table by this id.
    for (const row of securityMatrix) {
      expect(byProject.querySelectorAll(`[id="matrix-${row.id}"]`)).toHaveLength(1);
      expect(byLayer.querySelector(`[id="matrix-${row.id}"]`)).toBeNull();
    }
  });

  it('explains the postures once, above both views', () => {
    const container = renderPage();
    const section = container.querySelector('section#controls') as HTMLElement;
    const legends = within(section).getAllByRole('list', { name: 'Posture legend' });
    expect(legends).toHaveLength(1);
    const views = container.querySelector('[data-security-views]') as HTMLElement;
    expect(legends[0].compareDocumentPosition(views)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    expect(views.contains(legends[0])).toBe(false);
  });
});

describe('<SecurityPage> before production use', () => {
  it('puts the self-check under the checklist, where the link from other pages lands', () => {
    const container = renderPage();
    const section = container.querySelector('section#before-production') as HTMLElement;
    const check = section.querySelector('[data-self-check]') as HTMLElement;
    expect(check.id).toBe(SELF_CHECK_ID);
    expect(SELF_CHECK_PATH.endsWith(`#${check.id}`)).toBe(true);
    expect(container.querySelectorAll(`[id="${SELF_CHECK_ID}"]`)).toHaveLength(1);
    expect(within(check).getByRole('heading', { level: 3, name: readinessTitle })).toBeInTheDocument();
    const checklist = within(section).getAllByRole('list')[0];
    expect(checklist.compareDocumentPosition(check)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    expect(screen.getAllByRole('checkbox')).toHaveLength(15);
  });

  it('links the security controls from the self-check as a part of the same page', () => {
    const container = renderPage();
    const check = container.querySelector('[data-self-check]') as HTMLElement;
    const inPage = Array.from(check.querySelectorAll<HTMLAnchorElement>('a[href^="#"]'));
    expect(inPage.length).toBeGreaterThan(0);
    for (const link of inPage) {
      const id = link.getAttribute('href')?.slice(1) as string;
      expect(container.querySelectorAll(`[id="${id}"]`), id).toHaveLength(1);
    }
    // No link of the router points at a part of this page: such a link would not scroll.
    expect(check.querySelectorAll('a[href*="/reference/security/#"]')).toHaveLength(0);
  });

  it('keeps the heading order: the self-check is a part of its section', () => {
    const container = renderPage();
    const section = container.querySelector('section#before-production') as HTMLElement;
    const levels = Array.from(section.querySelectorAll('h2, h3, h4')).map((heading) => heading.tagName);
    expect(levels[0]).toBe('H2');
    // No level is skipped on the way down.
    levels.forEach((level, index) => {
      if (index === 0) return;
      expect(Number(level[1]) - Number(levels[index - 1][1])).toBeLessThanOrEqual(1);
    });
  });
});
