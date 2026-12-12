import { render, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it } from 'vitest';
import { getProjectById } from '../../content/data';
import { githubUrl } from '../../content/facts';
import { resolvedGovernPath } from '../../content/governPath';
import { POSTURE_LABELS } from '../../content/matrix';
import { PATHS, projectPath } from '../../paths';
import { GovernPath } from './GovernPath';

function renderPath() {
  return render(
    <MemoryRouter>
      <GovernPath />
    </MemoryRouter>,
  ).container;
}

const steps = resolvedGovernPath();

describe('<GovernPath>', () => {
  it('lists the eight steps in order, each a card with its verb as a heading and its sentence', () => {
    const container = renderPath();
    const list = container.querySelector('[data-govern-path]') as HTMLElement;
    expect(list.tagName).toBe('OL');
    const cards = Array.from(list.querySelectorAll<HTMLElement>(':scope > [data-step]'));
    expect(cards.map((card) => card.dataset.step)).toEqual(steps.map((step) => step.id));
    cards.forEach((card, index) => {
      const step = steps[index];
      expect(card.tagName).toBe('LI');
      expect(within(card).getByRole('heading', { level: 3 })).toHaveTextContent(step.title);
      expect(card).toHaveTextContent(step.text);
      // The list is ordered, so the number beside the heading is for the eye only.
      const number = within(card).getByText(String(step.number), { selector: 'span' });
      expect(number).toHaveAttribute('aria-hidden', 'true');
    });
  });

  it('names the projects that show a step, each a link to its page, in the order of the data', () => {
    const container = renderPath();
    for (const step of steps) {
      const card = container.querySelector(`[data-step="${step.id}"]`) as HTMLElement;
      const entries = Array.from(card.querySelectorAll<HTMLElement>('li[data-project]'));
      expect(entries.map((entry) => entry.dataset.project)).toEqual(step.shownBy.map((entry) => entry.projectId));
      expect(entries.length).toBeGreaterThan(0);
      step.shownBy.forEach((shown, index) => {
        const project = getProjectById(shown.projectId);
        expect(within(entries[index]).getByRole('link', { name: project?.shortName })).toHaveAttribute(
          'href',
          projectPath(shown.projectId),
        );
      });
    }
  });

  it('gives a project read from a matrix row the posture of its cell, in words', () => {
    const container = renderPath();
    const fromRows = steps.flatMap((step) => step.shownBy.filter((entry) => entry.posture).map((entry) => ({ step, entry })));
    expect(fromRows.length).toBeGreaterThan(0);
    for (const { step, entry } of fromRows) {
      const item = container.querySelector(`[data-step="${step.id}"] li[data-project="${entry.projectId}"]`) as HTMLElement;
      const badge = item.querySelector('[data-posture]') as HTMLElement;
      expect(badge.dataset.posture).toBe(entry.posture);
      expect(badge).toHaveTextContent(POSTURE_LABELS[entry.posture as keyof typeof POSTURE_LABELS].label);
      // The row linked under the step has the sources of its cells.
      expect(item.querySelectorAll('a[target="_blank"]')).toHaveLength(0);
    }
  });

  it('gives a project read from a control its condition and a source link that says what it is for', () => {
    const container = renderPath();
    const fromControls = steps.flatMap((step) =>
      step.shownBy.filter((entry) => !entry.posture).map((entry) => ({ step, entry })),
    );
    expect(fromControls.length).toBeGreaterThan(0);
    for (const { step, entry } of fromControls) {
      const item = container.querySelector(`[data-step="${step.id}"] li[data-project="${entry.projectId}"]`) as HTMLElement;
      expect(item.querySelector('[data-posture]')).toBeNull();
      if (entry.condition) expect(item).toHaveTextContent(entry.condition);
      expect(entry.sources.length).toBeGreaterThan(0);
      const name = getProjectById(entry.projectId)?.shortName;
      for (const source of entry.sources) {
        const link = within(item).getByRole('link', { name: `source for ${step.title}, ${name} (opens in new tab)` });
        expect(link).toHaveAttribute('href', githubUrl(source));
      }
    }
  });

  it('ends every step with where to compare the projects: a row of a matrix or a question of the concept page', () => {
    const container = renderPath();
    for (const step of steps) {
      const card = container.querySelector(`[data-step="${step.id}"]`) as HTMLElement;
      expect(step.compare.length).toBeGreaterThan(0);
      for (const target of step.compare) {
        const [label, href] =
          target.kind === 'capability'
            ? [`${target.name} in the capability matrix`, `${PATHS.conceptsCapabilityContracts}#matrix-${target.id}`]
            : target.kind === 'security'
              ? [`${target.name} in the security controls`, `${PATHS.referenceSecurity}#matrix-${target.id}`]
              : // A question is a card of the page the path is on: a link inside the page, which the browser scrolls to.
                [`${target.name}, under "Why the platform comes first"`, `#question-${target.id}`];
        expect(within(card).getByRole('link', { name: label })).toHaveAttribute('href', href);
      }
    }
    expect(steps.some((step) => step.compare.some((target) => target.kind === 'question'))).toBe(true);
  });

  it('writes nothing about a project itself: every link is a project, a source or a place to compare', () => {
    const container = renderPath();
    const links = Array.from(container.querySelectorAll<HTMLAnchorElement>('a'));
    const expected = steps.reduce(
      (sum, step) =>
        sum +
        step.shownBy.length +
        step.shownBy.reduce((count, entry) => count + (entry.posture ? 0 : entry.sources.length), 0) +
        step.compare.length,
      0,
    );
    expect(links).toHaveLength(expected);
  });
});
