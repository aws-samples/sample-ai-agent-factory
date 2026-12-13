import { render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it } from 'vitest';
import {
  billedCostLimitation,
  billedCostNote,
  costControls,
  costControlsLead,
  costControlsTitle,
  costDrivers,
  costLayers,
  costLayersLead,
  costLayersTitle,
  teardownDocumented,
  teardownNoteTitle,
} from '../../content/costControls';
import { getProjectById, projects } from '../../content/data';
import { githubUrl } from '../../content/facts';
import { POSTURE_LABELS } from '../../content/matrix';
import { PATHS, projectPath } from '../../paths';
import { COST_CONTROLS_ID, COST_LAYERS_ID, CostControlsSection, CostLayersSection } from './CostSections';
import { CostsAndCleanupPage } from './CostsAndCleanupPage';

function renderIn(children: React.ReactNode) {
  return render(<MemoryRouter>{children}</MemoryRouter>).container;
}

describe('<CostLayersSection>', () => {
  it('is a section of its own, under its title and lead', () => {
    const container = renderIn(<CostLayersSection />);
    const section = container.querySelector(`section#${COST_LAYERS_ID}`) as HTMLElement;
    expect(within(section).getByRole('heading', { level: 2 })).toHaveTextContent(costLayersTitle);
    expect(section).toHaveTextContent(costLayersLead);
  });

  it('shows the two layers side by side, each with the items of its list and the line that states them', () => {
    const container = renderIn(<CostLayersSection />);
    const cards = Array.from(container.querySelectorAll<HTMLElement>('[data-cost-layer]'));
    expect(cards.map((card) => card.dataset.costLayer)).toEqual(['shared', 'workstream']);
    cards.forEach((card, index) => {
      const layer = costLayers[index];
      expect(within(card).getByRole('heading', { level: 3 })).toHaveTextContent(layer.name);
      expect(card).toHaveTextContent(layer.carriedFor);
      expect(Array.from(card.querySelectorAll('ul > li')).map((item) => item.textContent)).toEqual(layer.items);
      const source = card.querySelector('[data-sources] a') as HTMLAnchorElement;
      expect(source).toHaveAttribute('href', githubUrl(layer.source));
    });
  });

  it('says what a layer comes to depends on, with its source, and gives no figure', () => {
    const container = renderIn(<CostLayersSection />);
    const section = container.querySelector(`section#${COST_LAYERS_ID}`) as HTMLElement;
    const drivers = within(section).getByText((_, element) => element?.tagName === 'P' && (element.textContent ?? '').startsWith(costDrivers.text));
    expect(within(drivers).getByRole('link', { name: 'source for what cost depends on (opens in new tab)' })).toHaveAttribute(
      'href',
      githubUrl(costDrivers.source),
    );
    // Where cost sits, never what it comes to: no amount and no currency anywhere in the section.
    expect(section.textContent).not.toMatch(/[$€£]|\bUSD\b|\bper (?:hour|month|day)\b/i);
  });
});

describe('<CostControlsSection>', () => {
  it('is a section of its own, under its title and lead', () => {
    const container = renderIn(<CostControlsSection />);
    const section = container.querySelector(`section#${COST_CONTROLS_ID}`) as HTMLElement;
    expect(within(section).getByRole('heading', { level: 2 })).toHaveTextContent(costControlsTitle);
    expect(section).toHaveTextContent(costControlsLead);
  });

  it('gives each project one card: its cell in the Cost row, with the posture in words', () => {
    const container = renderIn(<CostControlsSection />);
    const cards = Array.from(container.querySelectorAll<HTMLElement>('li[data-cost-control]'));
    expect(cards.map((card) => card.dataset.costControl)).toEqual(projects.map((project) => project.id));
    const controls = costControls();
    cards.forEach((card, index) => {
      const { projectId, cell } = controls[index];
      const project = getProjectById(projectId);
      expect(within(card).getByRole('heading', { level: 3 })).toHaveTextContent(project?.shortName ?? '');
      expect(within(card).getByRole('link', { name: project?.shortName })).toHaveAttribute('href', projectPath(projectId));
      expect(card.dataset.posture).toBe(cell.posture);
      expect(card.querySelector('[data-posture]:not(li)')).toHaveTextContent(POSTURE_LABELS[cell.posture].label);
      expect(card).toHaveTextContent(cell.text);
      // A cell that states a control carries the file that says so; "not applicable" has none to give.
      if (cell.source) expect(card.querySelector('[data-sources] a')).toHaveAttribute('href', githubUrl(cell.source));
      else expect(card.querySelector('[data-sources]')).toBeNull();
    });
    // A project without a cost control is shown as that, not left out.
    expect(controls.some((control) => control.cell.posture === 'not-applicable')).toBe(true);
  });

  it('leads from the cards to the Cost row beside the other capabilities', () => {
    renderIn(<CostControlsSection />);
    expect(screen.getByRole('link', { name: 'The Cost row beside the other capabilities' })).toHaveAttribute(
      'href',
      `${PATHS.conceptsCapabilityContracts}#matrix-cost`,
    );
  });

  it('names the billed cost view with what has to be on for it and what is not validated of it', () => {
    const container = renderIn(<CostControlsSection />);
    const note = container.querySelector('[data-cost-note="billed-cost"]') as HTMLElement;
    expect(within(note).getByRole('heading', { level: 3 })).toHaveTextContent(billedCostNote.title);
    expect(note).toHaveTextContent(billedCostNote.condition);
    expect(note).toHaveTextContent(billedCostNote.text);
    const limitation = billedCostLimitation();
    expect(within(note).getByRole('link', { name: limitation.title ?? limitation.text })).toHaveAttribute(
      'href',
      `${PATHS.referenceSupportEnvelope}#${limitation.id}`,
    );
    expect(within(note).getByRole('link', { name: "the portal's envelope" })).toHaveAttribute(
      'href',
      `${projectPath('blueprint')}#agent-factory-portal`,
    );
    expect(note.querySelector('[data-sources] a')).toHaveAttribute('href', githubUrl(billedCostNote.sources[0]));
  });

  it('counts teardown as a cost control and links each project that documents it to its section', () => {
    const container = renderIn(<CostControlsSection />);
    const note = container.querySelector('[data-cost-note="teardown"]') as HTMLElement;
    expect(within(note).getByRole('heading', { level: 3 })).toHaveTextContent(teardownNoteTitle);
    const links = Array.from(note.querySelectorAll<HTMLAnchorElement>('a'));
    const documented = teardownDocumented();
    expect(documented.length).toBeGreaterThan(0);
    expect(links.map((link) => link.getAttribute('href'))).toEqual(documented.map((id) => `#${id}`));
    expect(links.map((link) => link.textContent)).toEqual(documented.map((id) => getProjectById(id)?.shortName));
  });

  it('gives no figure: the section says what exists, not what it costs', () => {
    const container = renderIn(<CostControlsSection />);
    const section = container.querySelector(`section#${COST_CONTROLS_ID}`) as HTMLElement;
    expect(section.textContent).not.toMatch(/[$€£]|\bUSD\b/);
  });
});

describe('<CostsAndCleanupPage> with the two sections', () => {
  it('puts where cost sits and the cost controls before the sections by project', () => {
    const container = renderIn(<CostsAndCleanupPage />);
    expect(Array.from(container.querySelectorAll('section[id]')).map((section) => section.id)).toEqual([
      COST_LAYERS_ID,
      COST_CONTROLS_ID,
      ...projects.map((project) => project.id),
    ]);
  });

  it('offers a jump to each section of the page, the two new ones first', () => {
    const container = renderIn(<CostsAndCleanupPage />);
    const nav = screen.getByRole('navigation', { name: 'On this page' });
    const links = within(nav).getAllByRole('link');
    expect(links.map((link) => link.getAttribute('href'))).toEqual([
      `#${COST_LAYERS_ID}`,
      `#${COST_CONTROLS_ID}`,
      ...projects.map((project) => `#${project.id}`),
    ]);
    expect(links.slice(0, 2).map((link) => link.textContent)).toEqual(['Where cost sits', 'Cost controls']);
    // Every link inside the page finds its section.
    for (const link of Array.from(container.querySelectorAll<HTMLAnchorElement>('a[href^="#"]'))) {
      const id = link.getAttribute('href')?.slice(1) as string;
      expect(container.querySelectorAll(`[id="${id}"]`), id).toHaveLength(1);
    }
  });
});
