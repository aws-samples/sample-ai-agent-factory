import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { SITE_NAME } from '../../components/metaCollector';
import { adoptionRoutes } from '../../content/adoptionRoutes';
import { BRIEF_PRINT_LABEL, briefFoot, briefKicker, briefLead, briefRows, briefTitle, briefUse } from '../../content/brief';
import { projects } from '../../content/data';
import { githubUrl } from '../../content/facts';
import { ADOPT_PATH, BRIEF_ID, BRIEF_SHEET_ID, PATHS, SELF_CHECK_PATH } from '../../paths';
import { BriefSection } from './Brief';

function renderBrief() {
  return render(
    <MemoryRouter>
      <BriefSection />
    </MemoryRouter>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
  delete document.documentElement.dataset.print;
});

describe('<BriefSection>', () => {
  it('is a section of the concept page with its title, its lead and one button', () => {
    const { container } = renderBrief();
    const section = container.querySelector(`section#${BRIEF_ID}`) as HTMLElement;
    expect(within(section).getByRole('heading', { level: 2 })).toHaveTextContent(briefTitle);
    expect(section).toHaveTextContent(briefLead);
    const buttons = within(section).getAllByRole('button');
    expect(buttons.map((button) => button.textContent)).toEqual([BRIEF_PRINT_LABEL]);
    expect(buttons[0]).toHaveAttribute('type', 'button');
  });

  it('shows the sheet: its name, the seven rows in order, the foot and the address of the site', () => {
    const { container } = renderBrief();
    const sheet = container.querySelector(`article#${BRIEF_SHEET_ID}`) as HTMLElement;
    // The dot between the two is for the eye only: a screen reader hears the two names.
    expect(sheet).toHaveAccessibleName(`${SITE_NAME} ${briefKicker}`);
    expect(sheet.querySelector('p')).toHaveTextContent(`${SITE_NAME} · ${briefKicker}`);
    const rows = Array.from(sheet.querySelectorAll<HTMLElement>('[data-brief-row]'));
    expect(rows.map((row) => row.dataset.briefRow)).toEqual(briefRows.map((row) => row.id));
    // The print stylesheet finds the list of rows and each row by these attributes.
    const list = sheet.querySelector('dl[data-brief-rows]') as HTMLElement;
    for (const row of rows) expect(row.parentElement).toBe(list);
    rows.forEach((row, index) => {
      expect(row.querySelector('dt')).toHaveTextContent(briefRows[index].label);
      expect(row.querySelector('dd > p')).toHaveTextContent(briefRows[index].text);
    });
    expect(sheet).toHaveTextContent(briefFoot.text);
    expect(sheet).toHaveTextContent(`${briefFoot.originLabel} ${briefFoot.origin}`);
    // A sheet has no heading of its own inside the page's outline, and no figure to look up.
    expect(sheet.querySelectorAll('h1, h2, h3, h4')).toHaveLength(0);
  });

  it('numbers the three routes and names the four projects', () => {
    const { container } = renderBrief();
    const routes = container.querySelector('[data-brief-row="routes"] ol') as HTMLElement;
    expect(Array.from(routes.querySelectorAll('li')).map((item) => item.textContent)).toEqual(adoptionRoutes.map((route) => route.name));
    const repository = container.querySelector('[data-brief-row="repository"] ul') as HTMLElement;
    expect(Array.from(repository.querySelectorAll('li')).map((item) => item.textContent)).toEqual(
      projects.map((project) => `${project.shortName}: ${project.tagline}`),
    );
    // Only these two rows carry a list.
    expect(container.querySelectorAll('[data-brief-row] ol, [data-brief-row] ul')).toHaveLength(2);
  });

  it('leads from every row to the page that says it at length, with a plain link for a part of the concept page', () => {
    const { container } = renderBrief();
    const hrefs = (id: string) =>
      Array.from(container.querySelectorAll<HTMLAnchorElement>(`[data-brief-row="${id}"] [data-screen-only] a`)).map((link) =>
        link.getAttribute('href'),
      );
    // The brief is on the concept page, so its parts are fragments.
    expect(hrefs('problem')).toEqual(['#platform-first']);
    expect(hrefs('place')).toEqual(['#concept']);
    expect(hrefs('approach')).toEqual([PATHS.conceptsCapabilityContracts]);
    expect(hrefs('routes')).toEqual([`${PATHS.whichProject}#by-route`]);
    expect(hrefs('repository')).toEqual([PATHS.projects]);
    expect(hrefs('limits')).toEqual([PATHS.referenceSupportEnvelope]);
    expect(hrefs('next')).toEqual([SELF_CHECK_PATH, ADOPT_PATH]);
    // Every link of the sheet is one of those: they are what the print leaves out.
    const sheet = container.querySelector(`#${BRIEF_SHEET_ID}`) as HTMLElement;
    expect(sheet.querySelectorAll('a')).toHaveLength(sheet.querySelectorAll('[data-screen-only] a').length);
    expect(sheet.querySelectorAll('[data-screen-only]')).toHaveLength(briefRows.length);
  });

  it('says beside the sheet how the brief is used, and links the README lines it restates', () => {
    const { container } = renderBrief();
    const use = container.querySelector('[data-brief-use]') as HTMLElement;
    expect(use.closest(`#${BRIEF_SHEET_ID}`)).toBeNull();
    expect(within(use).getByRole('heading', { level: 3 })).toHaveTextContent(briefUse.title);
    expect(Array.from(use.querySelectorAll('li')).map((item) => item.textContent)).toEqual([...briefUse.points]);
    const links = Array.from(use.querySelectorAll<HTMLAnchorElement>('[data-sources] a')).map((link) => link.getAttribute('href'));
    const cited = [...briefRows.flatMap((row) => row.sources ?? []), ...briefFoot.sources, briefFoot.originSource];
    expect(links).toEqual([...new Set(cited.map((source) => githubUrl(source)))]);
    expect(links.length).toBeGreaterThanOrEqual(4);
  });

  it('prints the sheet alone: it marks the page for the print stylesheet and takes the mark off afterwards', () => {
    const print = vi.fn();
    vi.stubGlobal('print', print);
    renderBrief();
    expect(document.documentElement.dataset.print).toBeUndefined();
    fireEvent.click(screen.getByRole('button', { name: BRIEF_PRINT_LABEL }));
    expect(print).toHaveBeenCalledTimes(1);
    // The mark is the id of the sheet, which the rules of print.css look for.
    expect(document.documentElement.dataset.print).toBe(BRIEF_SHEET_ID);
    act(() => {
      window.dispatchEvent(new Event('afterprint'));
    });
    expect(document.documentElement.dataset.print).toBeUndefined();
  });

  it('takes the mark off when the reader leaves the page', () => {
    vi.stubGlobal('print', vi.fn());
    const view = renderBrief();
    fireEvent.click(screen.getByRole('button', { name: BRIEF_PRINT_LABEL }));
    view.unmount();
    expect(document.documentElement.dataset.print).toBeUndefined();
  });
});
