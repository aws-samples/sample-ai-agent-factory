import { render, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it } from 'vitest';
import { modulesPhrase, ROUTE_ROLE_LABELS } from '../../../content/adoptionRoutes';
import { getProjectById, projects } from '../../../content/data';
import { POSTURE_LABELS } from '../../../content/matrix';
import { byPosture, neighbourPhrase, whereItFits, whereItFitsNote } from '../../../content/whereItFits';
import { PATHS, projectPath } from '../../../paths';
import { WhereItFitsSection } from './WhereItFits';

const PROJECT_IDS = projects.map((project) => project.id);

function renderSection(projectId: (typeof PROJECT_IDS)[number]) {
  const { container } = render(
    <MemoryRouter>
      <WhereItFitsSection projectId={projectId} />
    </MemoryRouter>,
  );
  return container.querySelector('#where-it-fits') as HTMLElement;
}

describe('<WhereItFitsSection>', () => {
  it.each(PROJECT_IDS)('%s: is one section with three labelled lines and a note on whose reading they are', (projectId) => {
    const section = renderSection(projectId);
    expect(within(section).getByRole('heading', { level: 2 })).toHaveTextContent('Where it fits');
    const several = whereItFits(projectId).routes.length > 1;
    expect(Array.from(section.querySelectorAll('dt')).map((term) => term.textContent)).toEqual([
      several ? 'Routes it serves' : 'Route it serves',
      'Helps to answer',
      several ? 'On the same routes' : 'On the same route',
    ]);
    expect(section.querySelector(`[data-where-it-fits="${projectId}"]`)).not.toBeNull();
    expect(section).toHaveTextContent(whereItFitsNote);
  });

  it.each(PROJECT_IDS)('%s: links every route it serves to the route card, and says what it is on that route', (projectId) => {
    const section = renderSection(projectId);
    const { routes } = whereItFits(projectId);
    const items = Array.from(section.querySelectorAll<HTMLElement>('[data-fit-route]'));
    expect(items.map((item) => item.dataset.fitRoute)).toEqual(routes.map(({ route }) => route.id));
    items.forEach((item, index) => {
      const { route, role } = routes[index];
      const link = item.querySelector('a') as HTMLAnchorElement;
      expect(link).toHaveTextContent(`Route ${route.number}: ${route.name}`);
      expect(link).toHaveAttribute('href', `${PATHS.whichProject}#route-${route.id}`);
      const said = role === 'practice' ? `(${ROUTE_ROLE_LABELS[role]}, ${modulesPhrase(route.practice.modules)})` : `(${ROUTE_ROLE_LABELS[role]})`;
      expect(item).toHaveTextContent(said);
    });
  });

  it.each(PROJECT_IDS)('%s: names under each question the capabilities it has to show, with the posture of the matrix', (projectId) => {
    const section = renderSection(projectId);
    const { answers } = whereItFits(projectId);
    const items = Array.from(section.querySelectorAll<HTMLElement>('[data-fit-question]'));
    expect(items.map((item) => item.dataset.fitQuestion)).toEqual(answers.map((answer) => answer.question.id));
    items.forEach((item, index) => {
      const answer = answers[index];
      const [question, ...capabilityLinks] = Array.from(item.querySelectorAll('a'));
      expect(question).toHaveTextContent(answer.question.title);
      expect(question).toHaveAttribute('href', `${PATHS.conceptsAgentFactory}#question-${answer.question.id}`);
      const groups = byPosture(answer);
      const ordered = groups.flatMap((group) => group.capabilities);
      expect(capabilityLinks.map((link) => link.getAttribute('href'))).toEqual(
        ordered.map((capability) => `${PATHS.conceptsCapabilityContracts}#matrix-${capability.id}`),
      );
      capabilityLinks.forEach((link, position) => expect(link).toHaveTextContent(`${ordered[position].name} in the capability matrix`));
      // One badge per posture, in words: the line never says more than the matrix does.
      expect(Array.from(item.querySelectorAll('[data-posture]'), (badge) => badge.textContent)).toEqual(
        groups.map((group) => POSTURE_LABELS[group.posture].label),
      );
    });
  });

  it.each(PROJECT_IDS)('%s: links the projects beside it, once each, and says what each one is there', (projectId) => {
    const section = renderSection(projectId);
    const { neighbours } = whereItFits(projectId);
    const items = Array.from(section.querySelectorAll<HTMLElement>('[data-fit-neighbour]'));
    expect(items.map((item) => item.dataset.fitNeighbour)).toEqual(neighbours.map((neighbour) => neighbour.projectId));
    items.forEach((item, index) => {
      const neighbour = neighbours[index];
      const link = item.querySelector('a') as HTMLAnchorElement;
      expect(link).toHaveTextContent(getProjectById(neighbour.projectId)?.shortName ?? '');
      expect(link).toHaveAttribute('href', projectPath(neighbour.projectId));
      expect(item).toHaveTextContent(`: ${neighbourPhrase(neighbour)}`);
    });
    expect(items.some((item) => item.dataset.fitNeighbour === projectId)).toBe(false);
  });

  it('writes a list of capabilities the way a sentence does', () => {
    // The Blueprint has three capabilities to show for governance, all with one posture.
    const section = renderSection('blueprint');
    const governance = section.querySelector('[data-fit-question="governance"]') as HTMLElement;
    const names = Array.from(governance.querySelectorAll('a'))
      .slice(1)
      .map((link) => link.firstChild?.textContent ?? '');
    expect(names.length).toBeGreaterThan(2);
    const sentence = `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`;
    const visible = Array.from(governance.querySelectorAll('.visually-hidden')).reduce(
      (text, hidden) => text.replace(hidden.textContent ?? '', ''),
      governance.textContent ?? '',
    );
    expect(visible).toContain(sentence);
  });
});
