/**
 * Provenance tests for the content model.
 *
 * For every source pointer exported from the content modules: the cited file
 * exists in the repository, every `quote` is a verbatim substring of that file
 * (20 to 120 characters), and every `heading` is a real Markdown heading.
 * Also asserts that no content file contains an em-dash or any of the banned
 * phrases, and that the workflow that builds the site starts for every file
 * the site cites or renders.
 */
import { existsSync, readdirSync, readFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';

import * as adoptionRoutes from './adoptionRoutes';
import * as adoptWays from './adoptWays';
import * as brief from './brief';
import * as buildDay from './buildDay';
import * as costControls from './costControls';
import * as data from './data';
import { docs } from './docs';
import * as facts from './facts';
import * as faq from './faq';
import * as glossary from './glossary';
import * as limitations from './limitations';
import * as links from './links';
import * as matrix from './matrix';
import * as platformPicture from './platformPicture';
import * as quickstarts from './quickstarts';
import * as tracks from './tracks';

const CONTENT_DIR = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = resolve(CONTENT_DIR, '..', '..', '..');

const MODULES: Record<string, unknown> = {
  adoptionRoutes,
  adoptWays,
  brief,
  buildDay,
  costControls,
  data,
  facts,
  faq,
  glossary,
  limitations,
  matrix,
  platformPicture,
  quickstarts,
  tracks,
};

interface FilePointer {
  file: string;
  heading?: string;
  quote?: string;
}

interface Located extends FilePointer {
  path: string;
}

/** Recursively collect every object that carries a string `file` property. */
function collectPointers(value: unknown, path: string, out: Located[], seen = new Set<unknown>()): void {
  if (value === null || typeof value !== 'object') return;
  if (seen.has(value)) return;
  seen.add(value);

  if (Array.isArray(value)) {
    value.forEach((item, index) => collectPointers(item, `${path}[${index}]`, out, seen));
    return;
  }

  const record = value as Record<string, unknown>;
  if (typeof record.file === 'string') {
    out.push({
      path,
      file: record.file,
      heading: typeof record.heading === 'string' ? record.heading : undefined,
      quote: typeof record.quote === 'string' ? record.quote : undefined,
    });
  }
  for (const [key, child] of Object.entries(record)) {
    collectPointers(child, `${path}.${key}`, out, seen);
  }
}

const pointers: Located[] = [];
for (const [name, mod] of Object.entries(MODULES)) {
  collectPointers(mod, name, pointers);
}

interface UrlPointer {
  path: string;
  url: string;
  label?: string;
  file?: unknown;
  quote?: unknown;
  heading?: unknown;
}

/** Recursively collect every object that carries a string `url` property (external evidence). */
function collectUrlPointers(value: unknown, path: string, out: UrlPointer[], seen = new Set<unknown>()): void {
  if (value === null || typeof value !== 'object') return;
  if (seen.has(value)) return;
  seen.add(value);
  if (Array.isArray(value)) {
    value.forEach((item, index) => collectUrlPointers(item, `${path}[${index}]`, out, seen));
    return;
  }
  const record = value as Record<string, unknown>;
  if (typeof record.url === 'string' && typeof record.label === 'string') {
    out.push({
      path,
      url: record.url,
      label: record.label,
      file: record.file,
      quote: record.quote,
      heading: record.heading,
    });
  }
  for (const [key, child] of Object.entries(record)) {
    collectUrlPointers(child, `${path}.${key}`, out, seen);
  }
}

const urlPointers: UrlPointer[] = [];
for (const [name, mod] of Object.entries(MODULES)) {
  collectUrlPointers(mod, name, urlPointers);
}

const fileCache = new Map<string, string>();
function readRepoFile(file: string): string {
  const cached = fileCache.get(file);
  if (cached !== undefined) return cached;
  const text = readFileSync(join(REPO_ROOT, file), 'utf8');
  fileCache.set(file, text);
  return text;
}

function markdownHeadings(text: string): string[] {
  const headings: string[] = [];
  let inFence = false;
  for (const rawLine of text.split(/\r?\n/)) {
    const line = rawLine.trimEnd();
    if (/^\s*(```|~~~)/.test(line)) {
      inFence = !inFence;
      continue;
    }
    if (inFence) continue;
    const match = /^#{1,6}\s+(.+?)\s*#*\s*$/.exec(line);
    if (match) headings.push(match[1].trim());
  }
  return headings;
}

const PAGES_WORKFLOW = '.github/workflows/sample-agent-factory-pages.yml';

/** Every content module, the per-project ones that projects/projects.test.ts checks included. */
const EVERY_CONTENT_MODULE = import.meta.glob(['./*.ts', './projects/*.ts', '!./**/*.test.ts'], { eager: true });

/** The `paths:` list of one trigger of a workflow, read as text: the items under its `    paths:` key. */
function workflowPaths(workflow: string, trigger: 'push' | 'pull_request'): string[] {
  const lines = workflow.split(/\r?\n/);
  const start = lines.indexOf(`  ${trigger}:`);
  const paths: string[] = [];
  if (start === -1) return paths;
  let inPaths = false;
  for (const line of lines.slice(start + 1)) {
    if (/^ {0,2}\S/.test(line)) break; // the next trigger, or the end of `on:`
    if (/^ {4}\S/.test(line)) {
      inPaths = /^ {4}paths:\s*$/.test(line);
      continue;
    }
    if (!inPaths) continue;
    const item = /^ {6}- (['"]?)(.+?)\1\s*$/.exec(line);
    if (item) paths.push(item[2]);
  }
  return paths;
}

/**
 * A `paths:` filter pattern as a regular expression, for the three forms the workflow uses: a double star
 * before a slash matches any folders or none, a double star matches anything, a single star anything but a slash.
 */
function pathFilter(pattern: string): RegExp {
  let source = '';
  let index = 0;
  while (index < pattern.length) {
    if (pattern.startsWith('**/', index)) {
      source += '(?:.*/)?';
      index += 3;
    } else if (pattern.startsWith('**', index)) {
      source += '.*';
      index += 2;
    } else if (pattern[index] === '*') {
      source += '[^/]*';
      index += 1;
    } else {
      source += pattern[index].replace(/[.+?^${}()|[\]\\]/g, '\\$&');
      index += 1;
    }
  }
  return new RegExp(`^${source}$`);
}

describe('content sources', () => {
  it('collects at least one source from every module', () => {
    for (const name of Object.keys(MODULES)) {
      expect(pointers.some(p => p.path.startsWith(`${name}.`)), `${name} has sources`).toBe(true);
    }
  });

  const uniqueFiles = [...new Set(pointers.map(p => p.file))].sort();
  it.each(uniqueFiles)('cited file exists: %s', file => {
    expect(existsSync(join(REPO_ROOT, file))).toBe(true);
  });

  const quoted = pointers.filter(p => p.quote !== undefined);
  it.each(quoted.map(p => [p.path, p.file, p.quote as string] as const))(
    '%s quotes %s verbatim',
    (_path, file, quote) => {
      expect(quote.length, `quote too short: ${quote}`).toBeGreaterThanOrEqual(20);
      expect(quote.length, `quote too long: ${quote}`).toBeLessThanOrEqual(120);
      const text = readRepoFile(file);
      expect(text.includes(quote), `quote not found in ${file}: ${quote}`).toBe(true);
    },
  );

  const withHeading = pointers.filter(p => p.heading !== undefined);
  it.each(withHeading.map(p => [p.path, p.file, p.heading as string] as const))(
    '%s cites a real heading in %s',
    (_path, file, heading) => {
      const headings = markdownHeadings(readRepoFile(file));
      expect(headings, `heading "${heading}" not found in ${file}`).toContain(heading);
    },
  );

  it('url sources are absolute, labelled, and carry no file, quote or heading', () => {
    expect(urlPointers.length).toBeGreaterThan(0);
    for (const pointer of urlPointers) {
      expect(pointer.url, pointer.path).toMatch(/^https:\/\//);
      expect(pointer.label, pointer.path).toBeTruthy();
      expect(pointer.file, `${pointer.path} mixes file and url`).toBeUndefined();
      expect(pointer.quote, `${pointer.path} quotes a url source`).toBeUndefined();
      expect(pointer.heading, `${pointer.path} gives a heading for a url source`).toBeUndefined();
      expect(facts.githubUrl({ url: pointer.url, label: pointer.label })).toBe(pointer.url);
    }
    expect(facts.facts.workshop.status.source?.url).toBe(links.WORKSHOP_URL);
  });

  it('every project has facts, limitations, quickstarts and a matrix column', () => {
    for (const project of data.projects) {
      expect(facts.facts[project.id]).toBeDefined();
      expect(limitations.limitations[project.id].length).toBeGreaterThan(0);
      expect(limitations.validated[project.id]).toBeDefined();
      expect(quickstarts.getQuickstarts(project.id).length).toBeGreaterThan(0);
      for (const row of matrix.capabilityMatrix) expect(row.cells[project.id]).toBeDefined();
      for (const row of matrix.securityMatrix) expect(row.cells[project.id]).toBeDefined();
    }
  });

  it('facts with numbers carry a source or are marked not documented', () => {
    for (const [projectId, projectFacts] of Object.entries(facts.facts)) {
      for (const key of facts.FACT_KEYS) {
        const fact = projectFacts[key];
        const hasNumber = /\d/.test(fact.value);
        if (fact.notDocumented) {
          expect(fact.value, `${projectId}.${key}`).toBe(facts.NOT_DOCUMENTED_LABEL);
          continue;
        }
        if (hasNumber && !fact.source) {
          expect(fact.note, `${projectId}.${key} has a number but no source or note`).toBeTruthy();
        }
      }
    }
  });

  it('quickstart and matrix evidence, and every note on what stays behind, cite a file with a quote', () => {
    let checked = 0;
    const expectQuotedFile = (source: facts.Source, where: string): void => {
      expect(source.file, `${where} cites no file`).toBeTruthy();
      expect(source.quote, `${where} has no quote`).toBeTruthy();
      checked += 1;
    };

    for (const quickstart of quickstarts.quickstarts) {
      quickstart.steps.forEach((step, index) => {
        for (const source of step.evidence ?? []) expectQuotedFile(source, `${quickstart.id} step ${index + 1} evidence`);
      });
      const remains = quickstart.teardown.remains;
      if (!remains) continue;
      expect(remains.text.trim(), `${quickstart.id} says nothing about what stays behind`).not.toBe('');
      expect(remains.sources.length, `${quickstart.id} gives no source for what stays behind`).toBeGreaterThan(0);
      for (const source of remains.sources) expectQuotedFile(source, `${quickstart.id} what stays behind`);
    }

    for (const row of [...matrix.capabilityMatrix, ...matrix.securityMatrix]) {
      for (const [projectId, cell] of Object.entries(row.cells)) {
        for (const source of cell.evidence ?? []) expectQuotedFile(source, `${row.name} / ${projectId} evidence`);
      }
    }

    expect(checked).toBeGreaterThan(0);
  });

  it('the workflow that builds this site starts for every file the site cites or renders', () => {
    const workflow = readRepoFile(PAGES_WORKFLOW);
    const onPullRequest = workflowPaths(workflow, 'pull_request');
    expect(onPullRequest.length, `${PAGES_WORKFLOW} has no pull_request.paths`).toBeGreaterThan(0);
    expect(workflowPaths(workflow, 'push'), 'push.paths differs from pull_request.paths').toEqual(onPullRequest);
    // Only the forms pathFilter reads: a negation, a question mark or a bracket would be matched wrongly.
    for (const pattern of onPullRequest) expect(pattern, 'a pattern this test cannot read').toMatch(/^[\w./*-]+$/);

    const cited: Located[] = [];
    for (const [name, mod] of Object.entries(EVERY_CONTENT_MODULE)) collectPointers(mod, name, cited);
    expect(cited.some(pointer => pointer.path.startsWith('./projects/')), 'the per-project modules are read').toBe(true);
    expect(new Set(cited.map(pointer => pointer.file)).size).toBeGreaterThanOrEqual(new Set(pointers.map(p => p.file)).size);

    const filters = onPullRequest.map(pathFilter);
    const read = [...new Set([...cited.map(pointer => pointer.file), ...docs.map(doc => doc.sourcePath)])].sort();
    const notMatched = read.filter(file => !filters.some(filter => filter.test(file)));
    expect(notMatched, `no entry of pull_request.paths in ${PAGES_WORKFLOW} matches: ${notMatched.join(', ')}`).toEqual([]);
  });

  it('the blueprint validated envelope lists the twelve README bullets', () => {
    expect(limitations.validated.blueprint).toHaveLength(12);
    for (const item of limitations.validated.blueprint) {
      expect(item.source.heading).toBe('Live-validated reference envelope');
    }
  });

  it('the blueprint SCP list has one entry for each definition in the scps folder, and the site prints that count', () => {
    const onDisk = readdirSync(join(REPO_ROOT, facts.BLUEPRINT_SCP_DIR))
      .filter(name => /^scp-\d{2}-.+\.ts$/.test(name))
      .sort();
    expect(onDisk.length).toBeGreaterThan(0);
    expect(facts.blueprintScps.map(scp => scp.file)).toEqual(onDisk.map(name => `${facts.BLUEPRINT_SCP_DIR}/${name}`));
    expect(facts.blueprintScps.map(scp => scp.id)).toEqual(onDisk.map(name => `SCP-${name.slice(4, 6)}`));
    // Every place that states how many the Blueprint ships states the length of that list.
    const count = facts.blueprintScps.length;
    expect(facts.facts.blueprint.iac.value).toContain(`${count} service control policies`);
    expect(facts.facts.blueprint.authAndPolicy.value).toContain(`${count} SCPs`);
    expect(data.projects.find(project => project.id === 'blueprint')?.highlights).toContain(
      `AWS Organizations and ${count} SCPs`,
    );
    expect(tracks.sitePaths.find(path => path.id === 'evaluate-blueprint')?.whatYouGet).toContain(`${count} SCPs`);
    expect(glossary.glossary.find(term => term.id === 'scp')?.definition).toContain(`The Blueprint ships ${count}`);
    // The capability matrix counts the policies for the boundaries the README names, which are the
    // first twelve: the two after them serve one purpose each, are opt-in, and carry a note.
    const policy = matrix.capabilityMatrix.find(row => row.capabilityId === 'policy')?.cells.blueprint.text ?? '';
    const boundary = facts.blueprintScps.filter(scp => scp.note === undefined);
    expect(policy).toContain(`${boundary.length} SCPs for model, Region, Guardrail, Registry, Gateway and deployment boundaries`);
    expect(boundary.map(scp => scp.id)).toEqual(facts.blueprintScps.slice(0, boundary.length).map(scp => scp.id));
    // A policy that was validated attached once says so, with the README's line of that run behind it, and says
    // what is still not proven, with the README's bullet behind that. It no longer says that the attachment is
    // not validated, that the policy is not to be attached, or that a run was held or follows.
    const guardNote = facts.blueprintScps.find(scp => scp.id === 'SCP-14')?.note;
    expect(guardNote?.text).toMatch(/validated attached as a service control policy once, for 37 minutes 6 seconds, to one shared account/);
    expect(guardNote?.text).toMatch(/Another Region, and an attachment that stays in an account with real tenant deployments, are not proven/);
    expect(guardNote?.text).not.toMatch(/not validated live|attachment has not been validated|not to be attached|held before|follows/);
    expect(guardNote?.sources.map(source => [source.heading, source.quote])).toEqual([
      ['Agent Factory Portal envelope (opt-in)', 'the guard was attached once, for 37 minutes 6 seconds, to one shared account in `eu-west-1`'],
      ['Outside the current envelope', 'Not proven: any other Region; how soon a new session is bound after an attachment'],
    ]);
    for (const scp of facts.blueprintScps) {
      for (const source of scp.note?.sources ?? []) expect(source.quote, scp.id).toBeTruthy();
    }
  });

  it('every README bullet about the Agent Factory Portal outside the envelope is a limitation, word for word', () => {
    const readme = readRepoFile('enterprise-agentic-ai-platform-blueprint/README.md').split(/\r?\n/);
    const start = readme.indexOf('### Outside the current envelope');
    expect(start).toBeGreaterThan(-1);
    const bullets: string[] = [];
    for (const line of readme.slice(start + 1)) {
      if (/^#{1,6} /.test(line)) break;
      if (line.startsWith('- Agent Factory Portal')) bullets.push(line.slice(2));
    }
    const onSite = limitations.limitations.blueprint.filter(item => item.id.startsWith('blueprint-portal-'));
    expect(bullets.length).toBeGreaterThan(0);
    expect(onSite.map(item => item.text)).toEqual(bullets);
    for (const item of onSite) {
      expect(item.source.heading, item.id).toBe('Outside the current envelope');
      expect(item.source.quote, item.id).toBeTruthy();
      expect(item.text.startsWith(item.source.quote ?? ''), `${item.id} quotes the start of its bullet`).toBe(true);
    }
  });

  it('every site path cites a README source for what you get', () => {
    for (const path of tracks.sitePaths) {
      expect(path.source.file, path.id).toBeTruthy();
      expect(path.source.heading, path.id).toBeTruthy();
    }
  });

  it('capability matrix rows match the capabilities in data.ts', () => {
    const ids = data.capabilities.map(c => c.id).sort();
    const rows = matrix.capabilityMatrix.map(r => r.capabilityId).sort();
    expect(rows).toEqual(ids);
  });

  it('navigation paths use trailing slashes', () => {
    const walk = (items: data.NavItem[]): void => {
      for (const item of items) {
        expect(item.path.endsWith('/'), item.path).toBe(true);
        if (item.children) walk(item.children);
      }
    };
    walk(data.navigation);
  });

  it('github heading slugs follow GitHub rules', () => {
    expect(links.githubHeadingSlug('15. Known limitations and support envelope')).toBe(
      '15-known-limitations-and-support-envelope',
    );
    expect(links.githubHeadingSlug('6.1 One-time setup')).toBe('61-one-time-setup');
    expect(links.githubHeadingSlug('Tracked production hardening (not in this sample)')).toBe(
      'tracked-production-hardening-not-in-this-sample',
    );
    expect(links.githubHeadingSlug("What you'll build")).toBe('what-youll-build');
    expect(links.githubSourceUrl({ file: 'README.md', heading: 'Quick Start' })).toBe(
      `${links.REPO_URL}/blob/main/README.md#quick-start`,
    );
  });
});

describe('content copy rules', () => {
  const contentFiles = readdirSync(CONTENT_DIR)
    .filter(name => name.endsWith('.ts') && !name.endsWith('.test.ts'))
    .sort();

  // Patterns are assembled from pieces so this test file itself never contains
  // the banned text and stays clean under a plain grep of src/content.
  const banned: Array<[string, RegExp]> = [
    ['em-dash character (U+2014)', /\u2014/],
    ['publication-status phrase', new RegExp(['not', 'yet', 'published'].join(' '), 'i')],
    ['copy-of-another-repo word (m...)', new RegExp('mir' + 'ror', 'i')],
    ['copy-of-another-repo word (u...)', new RegExp('up' + 'stream', 'i')],
    ['other repository slug', new RegExp('low' + '[- ]?code|no' + '[- ]?code', 'i')],
  ];

  it.each(contentFiles)('%s contains no banned text', file => {
    const text = readFileSync(join(CONTENT_DIR, file), 'utf8');
    for (const [label, pattern] of banned) {
      const match = pattern.exec(text);
      expect(match, `${file} contains ${label} near: ${match ? text.slice(Math.max(0, match.index - 40), match.index + 40) : ''}`).toBeNull();
    }
  });

  it('workshop track names appear only on workshop-owned content', () => {
    const trackNames = /Fast Path|Build the Platform|Full Journey/;
    for (const path of tracks.sitePaths) {
      expect(trackNames.test(path.name), path.name).toBe(false);
      expect(trackNames.test(path.who), path.who).toBe(false);
      expect(trackNames.test(path.whatYouGet), path.whatYouGet).toBe(false);
    }
    for (const role of tracks.roleGuidance) {
      expect(trackNames.test(role.why), role.why).toBe(false);
    }
    for (const time of tracks.timeGuidance) {
      expect(trackNames.test(time.available), time.available).toBe(false);
      expect(trackNames.test(time.basis.value), time.basis.value).toBe(false);
    }
  });
});
