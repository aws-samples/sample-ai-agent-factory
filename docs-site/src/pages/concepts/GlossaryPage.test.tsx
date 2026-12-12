import { render, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it } from 'vitest';
import { glossary } from '../../content/glossary';
import { GlossaryPage } from './GlossaryPage';

function renderPage() {
  return render(
    <MemoryRouter>
      <GlossaryPage />
    </MemoryRouter>,
  ).container;
}

const siteTerms = glossary.filter((term) => term.onSite);

describe('<GlossaryPage> terms of this site', () => {
  it('names them under the introduction, each a plain link to its entry on the page', () => {
    const page = renderPage();
    const line = page.querySelector('[data-site-terms]') as HTMLElement;
    const links = Array.from(line.querySelectorAll('a'));
    // In the order of the page, which is the alphabet.
    expect(links.map((link) => link.textContent)).toEqual(siteTerms.map((term) => term.term).sort((a, b) => a.localeCompare(b)));
    for (const link of links) {
      const id = link.getAttribute('href')?.slice(1) ?? '';
      expect(link.getAttribute('href')).toBe(`#${id}`);
      expect(page.querySelector(`dt#${id}`), id).not.toBeNull();
    }
    expect(line).toHaveTextContent(/Each says so, and leads to the page that uses it\.$/);
  });

  it('leads from each of them to the page that uses it, before the related terms', () => {
    const page = renderPage();
    expect(siteTerms.length).toBeGreaterThan(0);
    for (const term of siteTerms) {
      const entry = (page.querySelector(`dt#${term.id}`) as HTMLElement).nextElementSibling as HTMLElement;
      const link = within(entry).getByRole('link', { name: term.onSite?.label });
      expect(link, term.id).toHaveAttribute('href', term.onSite?.to);
      expect(link.parentElement, term.id).toHaveTextContent(`On this site: ${term.onSite?.label}`);
      const related = Array.from(entry.querySelectorAll('p')).find((paragraph) => paragraph.textContent?.startsWith('See also:'));
      expect(related, term.id).toBeDefined();
      expect(link.compareDocumentPosition(related as HTMLElement), term.id).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    }
  });

  it('shows no such line under a term of the projects', () => {
    const page = renderPage();
    const lines = Array.from(page.querySelectorAll('dd p')).filter((paragraph) => paragraph.textContent?.startsWith('On this site:'));
    expect(lines).toHaveLength(siteTerms.length);
  });

  it('relates only terms that have an entry on the page', () => {
    const page = renderPage();
    const related = Array.from(page.querySelectorAll<HTMLAnchorElement>('dd p a[href^="#"]'));
    expect(related.length).toBeGreaterThan(0);
    for (const link of related) expect(page.querySelector(`dt${link.getAttribute('href')}`), link.getAttribute('href') ?? '').not.toBeNull();
  });
});
