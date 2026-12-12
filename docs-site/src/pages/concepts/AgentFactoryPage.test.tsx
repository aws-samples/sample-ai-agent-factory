import { act, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it } from 'vitest';
import { getProjectById } from '../../content/data';
import { githubUrl } from '../../content/facts';
import { governPath, governPathLead } from '../../content/governPath';
import { blob } from '../../content/links';
import {
  conceptLead,
  platformQuestions,
  platformQuestionsLead,
  platformQuestionsNote,
} from '../../content/platformPicture';
import { readinessGroups, readinessTitle } from '../../content/readiness';
import { projectPath, SELF_CHECK_PATH } from '../../paths';
import { clearTicked, setTicked } from '../reference/readinessStore';
import { AgentFactoryPage } from './AgentFactoryPage';

function renderPage() {
  return render(
    <MemoryRouter>
      <AgentFactoryPage />
    </MemoryRouter>,
  );
}

// The ticks of the self-check live in a module, so a test that ticks one clears it again.
afterEach(() => {
  act(() => clearTicked());
});

describe('<AgentFactoryPage>', () => {
  it('keeps its sections, with the platform questions straight after the concept, and ends with the brief', () => {
    const { container } = renderPage();
    expect(Array.from(container.querySelectorAll('section[id]')).map((section) => section.id)).toEqual([
      'concept',
      'platform-first',
      'site-grouping',
      'ships',
      'each-project',
      'governed',
      'brief',
    ]);
    expect(Array.from(container.querySelectorAll('h2')).map((heading) => heading.textContent)).toEqual([
      'The Agent Factory concept',
      'Why the platform comes first',
      'How this site groups the four projects',
      'How an engineer ships an agent (Blueprint)',
      'How each project actually ships an agent',
      'How an agent is governed and observed',
      'The idea on one page',
    ]);
  });

  it('opens the concept with the lead and the picture, before the definition', () => {
    const { container } = renderPage();
    const concept = container.querySelector('#concept') as HTMLElement;
    expect(concept).toHaveTextContent(conceptLead);
    const figure = concept.querySelector('[data-platform-picture]');
    expect(figure).not.toBeNull();
    const definition = within(concept).getByText('Agentic AI Factory');
    expect(figure?.compareDocumentPosition(definition)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
  });

  it('points at the root README by the headings it really has', () => {
    renderPage();
    expect(screen.getByRole('link', { name: /^README introduction/ })).toHaveAttribute(
      'href',
      blob('README.md', 'ai-agent-factory'),
    );
    for (const name of [/^What This Is/, /^root README/]) {
      expect(screen.getByRole('link', { name })).toHaveAttribute('href', blob('README.md', 'what-this-is'));
    }
  });

  it('asks the three questions as cards, each with a heading and its stage colour', () => {
    const { container } = renderPage();
    const section = container.querySelector('#platform-first') as HTMLElement;
    expect(section).toHaveTextContent(platformQuestionsLead);
    expect(section).toHaveTextContent(platformQuestionsNote);
    const cards = Array.from(section.querySelectorAll<HTMLElement>('[data-question]'));
    expect(cards.map((card) => card.dataset.question)).toEqual(platformQuestions.map((question) => question.id));
    // The project pages link to a question by this id.
    expect(cards.map((card) => card.id)).toEqual(platformQuestions.map((question) => `question-${question.id}`));
    cards.forEach((card, index) => {
      const question = platformQuestions[index];
      expect(card.tagName).toBe('LI');
      expect(card).toHaveAttribute('data-stage', question.stage);
      expect(within(card).getByRole('heading', { level: 3 })).toHaveTextContent(question.title);
    });
  });

  it('gives every control its project link and a source link that says what it is the source for', () => {
    const { container } = renderPage();
    const section = container.querySelector('#platform-first') as HTMLElement;
    const sourceLinks = within(section).getAllByRole('link', { name: /^source for: / });
    expect(sourceLinks).toHaveLength(platformQuestions.flatMap((question) => question.controls).length);
    // Nine links that all read "source" would be indistinguishable out of context.
    expect(new Set(sourceLinks.map((link) => link.textContent)).size).toBe(sourceLinks.length);

    for (const question of platformQuestions) {
      const card = section.querySelector(`[data-question="${question.id}"]`) as HTMLElement;
      for (const control of question.controls) {
        const item = within(card).getByText(control.text, { selector: 'p' }).closest('li') as HTMLElement;
        const source = within(item).getByRole('link', { name: `source for: ${control.text} (opens in new tab)` });
        expect(source).toHaveAttribute('href', githubUrl(control.source));
        expect(source.getAttribute('href')).toContain(`/blob/main/${control.source.file}`);
        for (const id of control.projectIds) {
          const project = getProjectById(id);
          expect(within(item).getByRole('link', { name: project?.shortName })).toHaveAttribute('href', projectPath(id));
        }
        if (control.condition) expect(item).toHaveTextContent(`, ${control.condition} · source`);
      }
    }
  });

  it('says where a control has to be switched on, and only there', () => {
    const { container } = renderPage();
    const section = container.querySelector('#platform-first') as HTMLElement;
    const conditional = platformQuestions.flatMap((question) => question.controls).filter((control) => control.condition);
    expect(conditional.length).toBeGreaterThan(0);
    expect(section.textContent?.match(/optional portal/g)).toHaveLength(conditional.length);
  });

  it('leads from the three questions to the self-check, after the note on whose reading they are', () => {
    const { container } = renderPage();
    const section = container.querySelector('#platform-first') as HTMLElement;
    const button = within(section).getByRole('link', { name: readinessTitle });
    expect(button).toHaveAttribute('href', SELF_CHECK_PATH);
    expect(SELF_CHECK_PATH).toMatch(/\/reference\/security\/#self-check$/);
    const note = within(section).getByText(platformQuestionsNote);
    expect(note.compareDocumentPosition(button)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    // One way in from this section: the button. The count under a question appears only after a tick.
    expect(section.querySelectorAll(`a[href="${SELF_CHECK_PATH}"]`)).toHaveLength(1);
  });

  it('shows no count under a question while nothing is ticked, as the prerendered page has none', () => {
    const { container } = renderPage();
    expect(container.querySelectorAll('[data-question-score]')).toHaveLength(0);
    expect(container.querySelector('#platform-first [data-pips]')).toBeNull();
  });

  it('shows under each question how many of its statements are ticked, once one is ticked', () => {
    const { container } = renderPage();
    const groups = readinessGroups();
    const [first, second] = groups;
    act(() => {
      setTicked(first.statements[0].id, true);
      setTicked(first.statements[1].id, true);
      setTicked(second.statements[0].id, true);
    });
    const expected: Record<string, number> = { [first.question.id]: 2, [second.question.id]: 1 };
    for (const group of groups) {
      const card = container.querySelector(`[data-question="${group.question.id}"]`) as HTMLElement;
      const score = card.querySelector(`[data-question-score="${group.question.id}"]`) as HTMLElement;
      const ticked = expected[group.question.id] ?? 0;
      expect(score).toHaveTextContent(`Your self-check: ${ticked} of ${group.statements.length}`);
      expect(within(score).getByRole('link', { name: 'Your self-check' })).toHaveAttribute('href', SELF_CHECK_PATH);
      // The pips repeat the count for the eye and are hidden from assistive technology.
      const pips = score.querySelector('[data-pips]') as HTMLElement;
      expect(pips).toHaveAttribute('aria-hidden', 'true');
      expect(pips.dataset.pips).toBe(String(ticked));
      expect(pips.querySelectorAll('[data-on]')).toHaveLength(ticked);
    }

    act(() => clearTicked());
    expect(container.querySelectorAll('[data-question-score]')).toHaveLength(0);
  });

  it('ends on the governed path, eight steps under its lead', () => {
    const { container } = renderPage();
    const section = container.querySelector('#governed') as HTMLElement;
    expect(section).toHaveTextContent(governPathLead);
    const steps = Array.from(section.querySelectorAll<HTMLElement>('[data-govern-path] > [data-step]'));
    expect(steps.map((step) => step.dataset.step)).toEqual(governPath.map((step) => step.id));
    expect(steps).toHaveLength(8);
    // A step links a question of this page by the id the question card carries.
    for (const link of Array.from(section.querySelectorAll<HTMLAnchorElement>('a[href*="#question-"]'))) {
      const id = link.getAttribute('href')?.split('#')[1] as string;
      expect(container.querySelector(`[id="${id}"]`)).not.toBeNull();
    }
  });
});
