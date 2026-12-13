import { render, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it } from 'vitest';
import { getProjectById, projects } from '../../content/data';
import { POSTURE_LABELS, securityMatrix } from '../../content/matrix';
import {
  layerTally,
  noLimitationNote,
  resolveLayers,
  securityLayers,
  securityLayersLead,
} from '../../content/securityLayers';
import { PATHS, projectPath } from '../../paths';
import { SecurityLayers } from './SecurityLayers';

function renderLayers() {
  return render(
    <MemoryRouter>
      <SecurityLayers />
    </MemoryRouter>,
  ).container;
}

const layers = resolveLayers();
const tally = layerTally(layers);

describe('<SecurityLayers>', () => {
  it('opens with its lead and the counts, each number beside what it counts', () => {
    const container = renderLayers();
    const root = container.querySelector('[data-security-layers]') as HTMLElement;
    expect(root).toHaveTextContent(securityLayersLead);
    const list = root.querySelector('[data-layer-tally]') as HTMLElement;
    expect(list.tagName).toBe('DL');
    const pairs = Array.from(list.children).map((pair) => ({
      term: pair.querySelector('dt')?.textContent,
      key: (pair.querySelector('dd') as HTMLElement).dataset.tally,
      count: Number(pair.querySelector('dd')?.textContent),
    }));
    expect(pairs).toEqual([
      { term: `Controls in the ${projects.length} projects`, key: 'controls', count: tally.controls },
      ...tally.byPosture.map((entry) => ({
        term: POSTURE_LABELS[entry.posture].label,
        key: entry.posture,
        count: entry.count,
      })),
      { term: 'Not covered', key: 'not-covered', count: tally.notCovered },
      { term: 'Limitations that stay with you', key: 'limitations', count: tally.limitations },
    ]);
    // Counted, not written: the postures add up to the controls, and with the gaps to every cell.
    expect(tally.byPosture.reduce((sum, entry) => sum + entry.count, 0)).toBe(tally.controls);
    expect(tally.controls + tally.notCovered).toBe(securityMatrix.length * projects.length);
  });

  it('lists the five layers in the order a call meets them, each a card', () => {
    const container = renderLayers();
    const cards = Array.from(container.querySelectorAll<HTMLElement>('ol > [data-layer]'));
    expect(cards.map((card) => card.dataset.layer)).toEqual(securityLayers.map((layer) => layer.id));
    expect(cards).toHaveLength(5);
    cards.forEach((card, index) => {
      const layer = layers[index];
      expect(card.tagName).toBe('LI');
      // The view is not shown when the page loads, so nothing in it is a place for a link to land on.
      expect(card.id).toBe('');
      // The number is drawn for the eye and said in the heading.
      expect(within(card).getByRole('heading', { level: 3 })).toHaveTextContent(`Layer ${layer.number}: ${layer.name}`);
      expect(within(card).getByText(String(layer.number), { selector: 'span[aria-hidden="true"]' })).toBeInTheDocument();
      expect(card).toHaveTextContent(layer.question);
    });
  });

  it('shows under each layer the rows of the security matrix it is made of, one cell for each project', () => {
    const container = renderLayers();
    for (const layer of layers) {
      const card = container.querySelector(`[data-layer="${layer.id}"]`) as HTMLElement;
      const blocks = Array.from(card.querySelectorAll<HTMLElement>('[data-control]'));
      expect(blocks.map((block) => block.dataset.control)).toEqual(layer.controlIds);
      for (const block of blocks) {
        const row = securityMatrix.find((entry) => entry.id === block.dataset.control);
        expect(within(block).getByRole('heading', { level: 4 })).toHaveTextContent(row?.name ?? '');
        const cells = Array.from(block.querySelectorAll<HTMLElement>('li[data-project]'));
        expect(cells.map((cell) => cell.dataset.project)).toEqual(projects.map((project) => project.id));
        for (const cell of cells) {
          const projectId = cell.dataset.project as keyof NonNullable<typeof row>['cells'];
          const matrixCell = row?.cells[projectId];
          expect(matrixCell).toBeDefined();
          if (!matrixCell) continue;
          // The cell is the matrix cell: same posture in words, same text.
          expect(cell.dataset.posture).toBe(matrixCell.posture);
          expect(cell.querySelector('[data-posture]')).toHaveTextContent(POSTURE_LABELS[matrixCell.posture].label);
          expect(cell).toHaveTextContent(matrixCell.text);
          expect(within(cell).getByRole('link', { name: getProjectById(projectId)?.shortName })).toHaveAttribute(
            'href',
            projectPath(projectId),
          );
          if (matrixCell.source) expect(cell.querySelector('[data-sources] a')).not.toBeNull();
        }
      }
    }
    // Every cell of the matrix is shown exactly once.
    expect(container.querySelectorAll('[data-control] li[data-project]')).toHaveLength(securityMatrix.length * projects.length);
  });

  it('ends each layer with what stays with the reader, each limitation a link to its card', () => {
    const container = renderLayers();
    let linked = 0;
    for (const layer of layers) {
      const yours = container.querySelector(`[data-layer="${layer.id}"] [data-stays-with-you]`) as HTMLElement;
      expect(within(yours).getByRole('heading', { level: 4 })).toHaveTextContent('Stays with you');
      const links = Array.from(yours.querySelectorAll<HTMLAnchorElement>('a'));
      expect(links.map((link) => link.getAttribute('href'))).toEqual(
        layer.limitations.map((entry) => `${PATHS.referenceSupportEnvelope}#${entry.limitation.id}`),
      );
      layer.limitations.forEach((entry, index) => {
        const item = links[index].closest('li') as HTMLElement;
        expect(item).toHaveTextContent(getProjectById(entry.projectId)?.shortName ?? '');
        expect(links[index]).toHaveTextContent(entry.context ? `${entry.context}: ${entry.label}` : entry.label);
      });
      if (layer.limitations.length === 0) expect(yours).toHaveTextContent(noLimitationNote);
      else expect(yours).not.toHaveTextContent(noLimitationNote);
      linked += links.length;
    }
    expect(linked).toBe(tally.limitations);
    // Both kinds of layer are in the data: one with limitations and one without.
    expect(layers.some((layer) => layer.limitations.length === 0)).toBe(true);
    expect(layers.some((layer) => layer.limitations.length > 0)).toBe(true);
  });

  it('says where every limitation is quoted in full', () => {
    const container = renderLayers();
    const root = container.querySelector('[data-security-layers]') as HTMLElement;
    const foot = root.lastElementChild as HTMLElement;
    expect(foot.tagName).toBe('P');
    expect(within(foot).getByRole('link', { name: 'support envelope' })).toHaveAttribute('href', PATHS.referenceSupportEnvelope);
  });
});
