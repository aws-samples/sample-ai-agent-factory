/**
 * Invariants of the picture the site opens with.
 *
 * `facts.test.ts` already reads every source pointer of `platformPicture.ts` against the
 * repository (the file exists, the quote is word for word, the heading is real). This file holds
 * what is particular to the module: which text may state something about a project, where its
 * evidence has to come from, and that the framing carries no number.
 */
import { describe, expect, it } from 'vitest';

import { implementsCapability } from './adoptionRoutes';
import { capabilities, getProjectByStage, projects, type JourneyStage, type ProjectId } from './data';
import type { Source } from './facts';
import { capabilityMatrix } from './matrix';
import {
  conceptLead,
  fitsWhen,
  homeIntro,
  picture,
  pictureUses,
  platformQuestions,
  platformQuestionsLead,
  platformQuestionsNote,
  readmeIntroSource,
  readmeWhatThisIsSource,
  storyChapters,
} from './platformPicture';

const STAGES: JourneyStage[] = ['learn', 'build', 'govern', 'scale'];

function folderOf(projectId: ProjectId): string {
  const project = projects.find((entry) => entry.id === projectId);
  if (!project) throw new Error(`unknown project ${projectId}`);
  return project.folder;
}

function expectQuoted(source: Source, where: string): void {
  expect(source.file, `${where} cites no file`).toBeTruthy();
  expect(source.quote, `${where} has no quote`).toBeTruthy();
}

/** Every sentence of the module that is framing: the site's reading, not a statement about a project. */
const FRAMING: Array<[string, string]> = [
  ['homeIntro.eyebrow', homeIntro.eyebrow],
  ['homeIntro.lead', homeIntro.lead],
  ['homeIntro.caption', homeIntro.caption],
  ['conceptLead', conceptLead],
  ['picture.heading.label', picture.heading.label],
  ...picture.heading.lines.map((line, index): [string, string] => [`picture.heading.lines[${index}]`, line]),
  ['picture.security.label', picture.security.label],
  ['picture.security.text', picture.security.text],
  ['picture.platform.kicker', picture.platform.kicker],
  ['picture.platform.title', picture.platform.title],
  ['picture.platform.parts', picture.platform.parts],
  ['picture.platform.promise', picture.platform.promise],
  ['picture.platform.text', picture.platform.text],
  ['picture.platform.here', picture.platform.here],
  ['picture.data.label', picture.data.label],
  ['picture.data.line', picture.data.line],
  ['picture.data.text', picture.data.text],
  ['picture.data.inSamples', picture.data.inSamples],
  ['picture.caption', picture.caption],
  ['platformQuestionsLead', platformQuestionsLead],
  ['platformQuestionsNote', platformQuestionsNote],
  ...pictureUses.flatMap((use): Array<[string, string]> => [
    [`pictureUses.${use.id}.title`, use.title],
    [`pictureUses.${use.id}.agents`, use.agents],
    [`pictureUses.${use.id}.text`, use.text],
  ]),
  ...Object.entries(fitsWhen).map(([id, text]): [string, string] => [`fitsWhen.${id}`, text]),
];

describe('the picture', () => {
  it('has the three uses, in order, each with two words for the narrow drawing', () => {
    expect(pictureUses.map((use) => use.id)).toEqual(['software', 'employees', 'processes']);
    for (const use of pictureUses) {
      // The drawing for a narrow window sets the title on two lines, one word each.
      expect(use.title.split(' '), use.id).toHaveLength(2);
    }
  });

  it('names only capabilities of the capability matrix, each once per use', () => {
    const known = new Set(capabilities.map((capability) => capability.id));
    for (const use of pictureUses) {
      expect(use.needs.length, use.id).toBeGreaterThanOrEqual(2);
      expect(new Set(use.needs).size, `${use.id} repeats a capability`).toBe(use.needs.length);
      for (const id of use.needs) expect(known.has(id), `${use.id} needs unknown capability ${id}`).toBe(true);
    }
  });

  it('says whose reading it is and marks one part as this repository', () => {
    expect(picture.caption).toMatch(/this site's reading/);
    expect(picture.caption).toMatch(/The repository implements one part of it: the platform\./);
    expect(picture.platform.here).toBe('This repository');
  });

  it('points at the root README by its real title', () => {
    expect(readmeIntroSource).toMatchObject({ file: 'README.md', heading: 'AI Agent Factory' });
    expect(readmeWhatThisIsSource).toMatchObject({ file: 'README.md', heading: 'What This Is' });
    expectQuoted(readmeIntroSource, 'readmeIntroSource');
    expectQuoted(readmeWhatThisIsSource, 'readmeWhatThisIsSource');
  });
});

describe('framing', () => {
  it.each(FRAMING)('%s carries no number', (_where, text) => {
    expect(text.trim()).not.toBe('');
    expect(text).not.toMatch(/\d/);
  });

  it('has a "fits when" line for every project', () => {
    expect(Object.keys(fitsWhen).sort()).toEqual(projects.map((project) => project.id).sort());
  });
});

describe('the Home story', () => {
  it('has copy for each of the four chapters', () => {
    expect(Object.keys(storyChapters).sort()).toEqual([...STAGES].sort());
  });

  it.each(STAGES)('%s: every claim is backed by a quote from the chapter project', (stage) => {
    const chapter = storyChapters[stage];
    const project = getProjectByStage(stage);
    expect(project, stage).toBeDefined();
    expect(chapter.description.trim()).not.toBe('');
    expect(chapter.caption.startsWith(`${project?.stageLabel} · `), chapter.caption).toBe(true);
    expect(chapter.evidence.length).toBeGreaterThan(0);
    for (const [index, source] of chapter.evidence.entries()) {
      expectQuoted(source, `${stage} evidence ${index + 1}`);
      expect(source.file?.startsWith(`${project?.folder}/`), `${stage} evidence ${index + 1} is not in ${project?.folder}`).toBe(true);
    }
    for (const fact of chapter.facts) {
      expect(fact.label.trim()).not.toBe('');
      expectQuoted(fact.source, `${stage} fact "${fact.label}"`);
      expect(fact.source.file?.startsWith(`${project?.folder}/`), `${stage} fact "${fact.label}"`).toBe(true);
    }
  });

  it('states the number of Self-Service templates as its README does', () => {
    const fact = storyChapters.build.facts.find((entry) => /templates/.test(entry.label));
    expect(fact?.label).toBe('Six templates');
    expect(fact?.source.quote).toMatch(/^Six one-click templates/);
  });

  it('describes the optional portal by what its README says it shows', () => {
    // The portal shows the whole fleet to the central roles only, so the chapter names the inventory.
    expect(storyChapters.scale.description).toMatch(/An optional portal shows one inventory of every agent\./);
    expect(storyChapters.scale.description).not.toMatch(/every role/);
    expect(storyChapters.scale.evidence.map((source) => source.quote)).toContain(
      'one inventory of every agent with its owner, state and risk level',
    );
  });
});

describe('why the platform comes first', () => {
  it('asks three questions with three controls each', () => {
    expect(platformQuestions.map((question) => question.id)).toEqual(['readiness', 'cost', 'governance']);
    for (const question of platformQuestions) {
      expect(STAGES, question.id).toContain(question.stage);
      expect(question.controls, question.id).toHaveLength(3);
    }
  });

  const controls = platformQuestions.flatMap((question) =>
    question.controls.map((control) => [`${question.id}: ${control.text}`, control] as const),
  );

  it.each(controls)('%s: names a project and quotes one of its files', (where, control) => {
    expect(control.text).not.toMatch(/\d/);
    expect(control.text.endsWith('.'), `${where} is a list item, not a sentence with a full stop`).toBe(false);
    expect(control.projectIds.length).toBeGreaterThan(0);
    expectQuoted(control.source, where);
    const folders = control.projectIds.map(folderOf);
    expect(folders.some((folder) => control.source.file?.startsWith(`${folder}/`)), `${where} cites ${control.source.file}`).toBe(true);
  });

  it('names, for each question, the capabilities of the matrix it is about', () => {
    const known = new Set(capabilities.map((capability) => capability.id));
    for (const question of platformQuestions) {
      expect(question.capabilityIds.length, question.id).toBeGreaterThan(0);
      expect(new Set(question.capabilityIds).size, `${question.id} repeats a capability`).toBe(question.capabilityIds.length);
      for (const id of question.capabilityIds) expect(known.has(id), `${question.id} names unknown capability ${id}`).toBe(true);
    }
  });

  it('puts under a question only controls of a project that implements one of its capabilities', () => {
    // The cards and the project pages read the same questions, so the two cannot disagree: a project that
    // shows a control under a question is also a project whose page says it answers that question.
    for (const question of platformQuestions) {
      const rows = capabilityMatrix.filter((row) => question.capabilityIds.includes(row.capabilityId));
      expect(rows).toHaveLength(question.capabilityIds.length);
      for (const control of question.controls) {
        const shown = control.projectIds.some((projectId) => rows.some((row) => implementsCapability(row.cells[projectId])));
        expect(shown, `${question.id}: ${control.text}`).toBe(true);
      }
    }
  });

  it('says so where a control has to be switched on', () => {
    // Both controls below exist only where a deployment has opted in to the Blueprint's portal.
    for (const text of ['One agent can be stopped without touching the others', 'Approval comes from someone other than the author']) {
      const control = controls.map(([, entry]) => entry).find((entry) => entry.text === text);
      expect(control?.condition, text).toMatch(/optional portal/);
    }
  });

  it('keeps the controls distinct', () => {
    const texts = controls.map(([, control]) => control.text);
    expect(new Set(texts).size).toBe(texts.length);
  });
});
