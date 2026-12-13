import { render, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it } from 'vitest';
import { githubUrl } from '../../../content/facts';
import {
  PORTAL_OPT_IN_LABELS,
  PORTAL_RULES_FIRST,
  portalEyebrow,
  portalPurpose,
  portalRoles,
  portalRolesNote,
  portalRules,
  portalRulesFirstTitle,
  portalViews,
  portalViewsNote,
  portalViewsTitle,
} from '../../../content/projects/blueprint-portal';
import { BlueprintSections } from './BlueprintSections';
import { PortalRoles, PortalRulesFirst, PortalViews } from './PortalOverview';

function renderIn(children: React.ReactNode) {
  return render(<MemoryRouter>{children}</MemoryRouter>).container;
}

describe('<PortalRulesFirst>', () => {
  it('shows three rules under their heading, each with the words and the source of the full list', () => {
    const container = renderIn(<PortalRulesFirst />);
    expect(within(container).getByRole('heading', { level: 3 })).toHaveTextContent(portalRulesFirstTitle);
    const cards = Array.from(container.querySelectorAll<HTMLElement>('[data-portal-rules-first] > [data-rule]'));
    expect(cards.map((card) => card.dataset.rule)).toEqual([...PORTAL_RULES_FIRST]);
    for (const card of cards) {
      const rule = portalRules.find((entry) => entry.id === card.dataset.rule);
      expect(card.tagName).toBe('LI');
      expect(card.querySelector('p')).toHaveTextContent(rule?.text ?? '');
      const links = Array.from(card.querySelectorAll<HTMLAnchorElement>('[data-sources] a'));
      expect(links.length).toBeGreaterThan(0);
      expect(new Set(rule?.sources.map(githubUrl))).toEqual(new Set(links.map((link) => link.getAttribute('href'))));
    }
  });
});

describe('<PortalRoles>', () => {
  it('gives each role of the guide one card, in its order, with the name the portal uses and its persona', () => {
    const container = renderIn(<PortalRoles />);
    expect(within(container).getByRole('heading', { level: 3 })).toHaveTextContent('What each role reads and may decide');
    const cards = Array.from(container.querySelectorAll<HTMLElement>('[data-portal-roles] > [data-role]'));
    expect(cards.map((card) => card.dataset.role)).toEqual(portalRoles.map((role) => role.id));
    expect(cards).toHaveLength(7);
    cards.forEach((card, index) => {
      const role = portalRoles[index];
      const heading = within(card).getByRole('heading', { level: 4 });
      expect(heading).toHaveTextContent(role.id);
      expect(heading.querySelector('code')).toHaveTextContent(role.id);
      expect(card).toHaveTextContent(role.persona);
    });
  });

  it('says what each role reads and what it may decide, opt-in by opt-in', () => {
    const container = renderIn(<PortalRoles />);
    for (const role of portalRoles) {
      const card = container.querySelector(`[data-role="${role.id}"]`) as HTMLElement;
      const pairs = Array.from(card.querySelectorAll('dl > div')).map((pair) => ({
        term: pair.querySelector('dt')?.textContent,
        value: pair.querySelector('dd') as HTMLElement,
      }));
      expect(pairs.map((pair) => pair.term)).toEqual(['Reads', 'May decide']);
      expect(pairs[0].value).toHaveTextContent(role.reads);
      const decided = Array.from(pairs[1].value.querySelectorAll('li')).map((item) => item.textContent);
      expect(decided).toEqual(role.decisions.map((decision) => `${PORTAL_OPT_IN_LABELS[decision.optIn]}: ${decision.text}`));
      // A role that decides nothing says so; it does not show an empty list.
      if (role.decisions.length === 0) {
        expect(pairs[1].value).toHaveTextContent('Nothing, with any opt-in.');
        expect(pairs[1].value.querySelector('ul')).toBeNull();
      }
    }
  });

  it('links every card to the rows of the guide it is read from', () => {
    const container = renderIn(<PortalRoles />);
    for (const role of portalRoles) {
      const card = container.querySelector(`[data-role="${role.id}"]`) as HTMLElement;
      const hrefs = Array.from(card.querySelectorAll<HTMLAnchorElement>('[data-sources] a')).map((link) => link.getAttribute('href'));
      const expected = [role.source, ...role.decisions.flatMap((decision) => decision.sources)].map(githubUrl);
      expect(new Set(hrefs)).toEqual(new Set(expected));
      // Rows under one heading collapse into one link.
      expect(hrefs).toHaveLength(new Set(expected).size);
    }
  });

  it('ends with what holds for every decision', () => {
    const container = renderIn(<PortalRoles />);
    const list = container.querySelector('[data-portal-roles]') as HTMLElement;
    const note = list.nextElementSibling as HTMLElement;
    expect(note.tagName).toBe('P');
    expect(note).toHaveTextContent(portalRolesNote.text);
    expect(note.querySelector('[data-sources] a')).not.toBeNull();
  });
});

describe('<PortalViews>', () => {
  it('draws the three views as figures, each with its title, its parts and a caption that says what it is', () => {
    const container = renderIn(<PortalViews />);
    expect(within(container).getByRole('heading', { level: 3 })).toHaveTextContent(portalViewsTitle);
    const figures = Array.from(container.querySelectorAll<HTMLElement>('[data-portal-views] > figure[data-portal-view]'));
    expect(figures.map((figure) => figure.dataset.portalView)).toEqual(portalViews.map((view) => view.id));
    figures.forEach((figure, index) => {
      const view = portalViews[index];
      expect(within(figure).getByRole('heading', { level: 4 })).toHaveTextContent(view.title);
      const lists = Array.from(figure.querySelectorAll<HTMLElement>('ul'));
      expect(lists).toHaveLength(view.parts.length);
      view.parts.forEach((part, partIndex) => {
        const block = lists[partIndex].parentElement as HTMLElement;
        expect(block.firstElementChild).toHaveTextContent(part.title);
        expect(Array.from(lists[partIndex].children).map((line) => line.firstElementChild?.textContent)).toEqual(
          part.lines.map((line) => line.name),
        );
        for (const line of part.lines) {
          if (line.meaning) expect(lists[partIndex]).toHaveTextContent(line.meaning);
        }
        if (part.note) expect(block).toHaveTextContent(part.note);
        expect(lists[partIndex].hasAttribute('data-compact')).toBe(part.compact === true);
      });
      const caption = figure.querySelector('figcaption') as HTMLElement;
      expect(caption.textContent?.startsWith('Illustration. ')).toBe(true);
      expect(caption).toHaveTextContent(view.text);
      expect(caption.querySelector('[data-sources] a')).not.toBeNull();
    });
  });

  it('is a drawing: nothing in a frame can be pressed, and no picture of a running portal is shown', () => {
    const container = renderIn(<PortalViews />);
    for (const figure of Array.from(container.querySelectorAll('figure[data-portal-view]'))) {
      const frame = figure.firstElementChild as HTMLElement;
      expect(frame.querySelectorAll('a, button, input, select, textarea, [role], [tabindex]')).toHaveLength(0);
      // Words in boxes and nothing else. The only link is the source, in the caption under the frame.
      expect(frame.querySelectorAll('img, picture, svg, video, canvas')).toHaveLength(0);
      expect(figure.querySelectorAll('img, picture, video, canvas')).toHaveLength(0);
    }
    const views = container.querySelector('[data-portal-views]') as HTMLElement;
    expect(views.nextElementSibling).toHaveTextContent(portalViewsNote);
  });
});

describe('the portal section of the Blueprint page', () => {
  function portalSection(): HTMLElement {
    const container = renderIn(<BlueprintSections />);
    return container.querySelector('section#agent-factory-portal') as HTMLElement;
  }

  it('carries the small label above its title, and keeps the title', () => {
    const section = portalSection();
    expect(within(section).getByRole('heading', { level: 2 })).toHaveTextContent('Agent Factory Portal (opt-in)');
    const heading = section.querySelector('[data-section-heading]') ?? section.firstElementChild;
    expect(heading).toHaveTextContent(portalEyebrow);
  });

  it('says what the portal is for before anything else it adds', () => {
    const section = portalSection();
    const purpose = within(section).getByText(
      (_, element) => element?.tagName === 'P' && (element.textContent ?? '').startsWith(portalPurpose.text),
    );
    const first = section.querySelector('[data-portal-rules-first]') as HTMLElement;
    expect(purpose.compareDocumentPosition(first)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    expect(purpose.querySelector('[data-sources] a')).not.toBeNull();
  });

  it('orders its parts: the rules first, the roles, the views, then what was validated and the full list', () => {
    const section = portalSection();
    expect(Array.from(section.querySelectorAll('h3')).map((heading) => heading.textContent)).toEqual([
      portalRulesFirstTitle,
      'What each role reads and may decide',
      portalViewsTitle,
      'What was validated',
      'Rules it keeps',
      'Not validated live',
      'Read the guide and the evidence',
    ]);
    const validated = within(section).getByRole('heading', { level: 3, name: 'What was validated' });
    const table = section.querySelector('table') as HTMLElement;
    const views = section.querySelector('[data-portal-views]') as HTMLElement;
    expect(views.compareDocumentPosition(validated)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    expect(validated.compareDocumentPosition(table)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
  });

  it('still lists every rule below: the three shown first are repeated there, not moved', () => {
    const section = portalSection();
    const rulesHeading = within(section).getByRole('heading', { level: 3, name: 'Rules it keeps' });
    const list = rulesHeading.nextElementSibling as HTMLElement;
    expect(list.tagName).toBe('UL');
    expect(list.children).toHaveLength(portalRules.length);
    for (const id of PORTAL_RULES_FIRST) {
      const rule = portalRules.find((entry) => entry.id === id);
      expect(list).toHaveTextContent(rule?.text ?? '');
    }
  });
});
