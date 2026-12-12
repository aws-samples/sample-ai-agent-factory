import { render, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it } from 'vitest';
import { getProjectByStage, type JourneyStage } from '../../content/data';
import { homeIntro, picture, pictureUses, storyChapters } from '../../content/platformPicture';
import { JourneyStory } from './JourneyStory';

const STAGES: JourneyStage[] = ['learn', 'build', 'govern', 'scale'];

function renderStory() {
  return render(
    <MemoryRouter>
      <JourneyStory />
    </MemoryRouter>,
  ).container;
}

/** The text of an SVG drawing: one entry per `<text>` element. */
function labels(drawing: Element): string[] {
  return Array.from(drawing.querySelectorAll('text')).map((text) => text.textContent ?? '');
}

describe('<JourneyStory>', () => {
  it('opens with the wording of the picture and keeps the site name as its only h1', () => {
    const story = renderStory();
    const intro = story.querySelector('section[data-story-stage="intro"]') as HTMLElement;
    expect(intro).toHaveTextContent(homeIntro.eyebrow);
    expect(intro).toHaveTextContent(homeIntro.lead);
    const headings = story.querySelectorAll('h1');
    expect(headings).toHaveLength(1);
    expect(headings[0]).toHaveTextContent('Agentic AIFactory');
    expect(within(intro).getByRole('link', { name: 'Begin the journey' })).toHaveAttribute('href', '#story-learn');
  });

  it.each(STAGES)('%s: says what the content module says, after the project name', (stage) => {
    const story = renderStory();
    const chapter = story.querySelector(`#story-${stage}`) as HTMLElement;
    const project = getProjectByStage(stage);
    expect(chapter.querySelector('p > strong')).toHaveTextContent(`${project?.name}.`);
    expect(chapter).toHaveTextContent(`${project?.name}. ${storyChapters[stage].description}`);
    for (const fact of storyChapters[stage].facts) {
      expect(within(chapter).getByText(fact.label, { selector: 'span' })).toBeInTheDocument();
    }
  });

  it('adds the sourced facts to the chapters they belong to, and to the sentence for screen readers', () => {
    const story = renderStory();
    expect(within(story.querySelector('#story-learn') as HTMLElement).getByText('Also as a build day')).toBeInTheDocument();
    expect(within(story.querySelector('#story-build') as HTMLElement).getByText('Six templates')).toBeInTheDocument();
    expect(within(story.querySelector('#story-scale') as HTMLElement).getByText('Operate the fleet')).toBeInTheDocument();
    for (const stage of ['learn', 'govern'] as const) {
      const chapter = story.querySelector(`#story-${stage}`) as HTMLElement;
      expect(chapter).not.toHaveTextContent('Six templates');
      expect(chapter).not.toHaveTextContent('Operate the fleet');
    }
    for (const stage of ['build', 'govern', 'scale'] as const) {
      expect(story.querySelector(`#story-${stage}`) as HTMLElement).not.toHaveTextContent('Also as a build day');
    }
    const sentence = Array.from(story.querySelectorAll('span')).find((span) =>
      span.textContent?.startsWith('The illustrations are conceptual, not live AWS resources.'),
    );
    expect(sentence).toBeDefined();
    expect(sentence).toHaveTextContent('Platform & ML engineers, First deploy, Also as a build day');
    expect(sentence).toHaveTextContent('AI/ML engineers, First deploy, Six templates');
    expect(sentence).toHaveTextContent('Platform & security engineers, Multi-account, Operate the fleet.');
  });

  it('draws the intro picture twice, once for a wide and once for a narrow window', () => {
    const story = renderStory();
    const intro = story.querySelector('[data-scene] > :nth-child(2)') as HTMLElement;
    const drawings = Array.from(intro.querySelectorAll('svg'));
    expect(drawings.map((drawing) => drawing.getAttribute('data-drawing'))).toEqual(['wide', 'compact']);
    const [wide, compact] = drawings.map(labels);

    // Both drawings carry the picture: the three uses, the platform as this repository, the data under it.
    for (const drawing of [wide, compact]) {
      expect(drawing).toContain(picture.security.label.toUpperCase());
      expect(drawing).toContain(picture.platform.kicker.toUpperCase());
      expect(drawing).toContain(picture.platform.title);
      expect(drawing).toContain(picture.platform.parts);
      expect(drawing.filter((label) => label === picture.platform.here.toUpperCase())).toHaveLength(1);
      expect(drawing).toContain(picture.data.label.toUpperCase());
      expect(drawing).toContain(picture.data.line);
    }

    // The wide drawing has room for the heading above the frame and for a line under each title.
    expect(wide).toContain(picture.heading.label.toUpperCase());
    for (const line of picture.heading.lines) expect(wide).toContain(line);
    for (const use of pictureUses) {
      expect(wide).toContain(use.title);
      expect(wide).toContain(use.agents.toUpperCase());
      // The narrow drawing sets the title on two lines, and has no room for the line under it.
      for (const word of use.title.split(' ')) expect(compact).toContain(word);
      expect(compact).not.toContain(use.title);
      expect(compact).not.toContain(use.agents.toUpperCase());
    }
    expect(compact).not.toContain(picture.heading.label.toUpperCase());
    for (const line of picture.heading.lines) expect(compact).not.toContain(line);
  });

  it('defines every gradient and filter once, outside the scenes, and refers only to what is defined', () => {
    const story = renderStory();
    const scenes = story.querySelector('[data-scene]') as HTMLElement;
    const definitions = scenes.firstElementChild as SVGSVGElement;
    expect(definitions.tagName.toLowerCase()).toBe('svg');
    expect(definitions).toHaveAttribute('aria-hidden', 'true');
    expect(definitions.querySelectorAll('text')).toHaveLength(0);

    const ids = Array.from(story.querySelectorAll('[id]')).map((node) => node.id);
    expect(new Set(ids).size, 'an id is used twice').toBe(ids.length);
    const defined = Array.from(definitions.querySelectorAll('defs > [id]')).map((node) => node.id);
    expect(defined.sort()).toEqual(['story-glow', 'story-layer-gradient', 'story-shadow']);
    // No scene brings definitions of its own: one that is not displayed would take them with it.
    expect(story.querySelectorAll('defs')).toHaveLength(1);

    const referenced = new Set(
      Array.from(story.querySelectorAll('[filter]')).map((node) => node.getAttribute('filter')?.match(/^url\(#(.+)\)$/)?.[1]),
    );
    expect(referenced.size).toBeGreaterThan(0);
    for (const id of referenced) expect(defined, `filter ${id} is not defined`).toContain(id);
  });

  it('keeps every drawing out of the accessibility tree', () => {
    const story = renderStory();
    const drawings = story.querySelectorAll('[data-scene] svg');
    // One for the definitions, two for the intro, one for each of the four chapters.
    expect(drawings).toHaveLength(7);
    for (const drawing of drawings) {
      expect(drawing).toHaveAttribute('aria-hidden', 'true');
      expect(drawing).toHaveAttribute('focusable', 'false');
    }
  });
});
