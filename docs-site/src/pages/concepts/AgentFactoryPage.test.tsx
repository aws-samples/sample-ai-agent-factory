import { render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it } from 'vitest';
import { getProjectById } from '../../content/data';
import { githubUrl } from '../../content/facts';
import { blob } from '../../content/links';
import {
  conceptLead,
  platformQuestions,
  platformQuestionsLead,
  platformQuestionsNote,
} from '../../content/platformPicture';
import { projectPath } from '../../paths';
import { AgentFactoryPage } from './AgentFactoryPage';

function renderPage() {
  return render(
    <MemoryRouter>
      <AgentFactoryPage />
    </MemoryRouter>,
  );
}

describe('<AgentFactoryPage>', () => {
  it('keeps its sections, with the platform questions straight after the concept', () => {
    const { container } = renderPage();
    expect(Array.from(container.querySelectorAll('section[id]')).map((section) => section.id)).toEqual([
      'concept',
      'platform-first',
      'site-grouping',
      'ships',
      'each-project',
    ]);
    expect(Array.from(container.querySelectorAll('h2')).map((heading) => heading.textContent)).toEqual([
      'The Agent Factory concept',
      'Why the platform comes first',
      'How this site groups the four projects',
      'How an engineer ships an agent (Blueprint)',
      'How each project actually ships an agent',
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
});
