/**
 * Provenance tests for the per-project content modules in this folder.
 *
 * Same contract as ../facts.test.ts: every cited file exists, every `quote` is
 * a verbatim substring of its file (20 to 120 characters), every `heading` is a
 * real Markdown heading, and no file here contains an em-dash or a banned
 * phrase. Plus structural checks: the package groups cover packages/ exactly,
 * the golden-path folders exist, the policy purposes match the .cedar files and
 * the manifest, and every statement of the featured policy has one note.
 */
import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';

import { projects } from '../data';
import { docById } from '../docs';
import * as blueprint from './blueprint-golden-paths';
import * as portal from './blueprint-portal';
import * as evidence from './evidence';
import * as gateway from './mcp-gateway-demo';
import * as selfService from './self-service-sections';
import * as whatItIs from './what-it-is';
import * as workshop from './workshop-modules';

const DIR = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = resolve(DIR, '..', '..', '..', '..');

const MODULES: Record<string, unknown> = { blueprint, evidence, gateway, portal, selfService, whatItIs, workshop };

interface Located {
  path: string;
  file: string;
  heading?: string;
  quote?: string;
}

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
  for (const [key, child] of Object.entries(record)) collectPointers(child, `${path}.${key}`, out, seen);
}

const pointers: Located[] = [];
for (const [name, mod] of Object.entries(MODULES)) collectPointers(mod, name, pointers);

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

describe('project content sources', () => {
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
  it.each(quoted.map(p => [p.path, p.file, p.quote as string] as const))('%s quotes %s verbatim', (_path, file, quote) => {
    expect(quote.length, `quote too short: ${quote}`).toBeGreaterThanOrEqual(20);
    expect(quote.length, `quote too long: ${quote}`).toBeLessThanOrEqual(120);
    expect(readRepoFile(file).includes(quote), `quote not found in ${file}: ${quote}`).toBe(true);
  });

  const withHeading = pointers.filter(p => p.heading !== undefined);
  it.each(withHeading.map(p => [p.path, p.file, p.heading as string] as const))(
    '%s cites a real heading in %s',
    (_path, file, heading) => {
      expect(markdownHeadings(readRepoFile(file)), `heading "${heading}" not found in ${file}`).toContain(heading);
    },
  );
});

describe('blueprint folders', () => {
  it('package groups cover every folder under packages/ exactly once', () => {
    const onDisk = readdirSync(join(REPO_ROOT, blueprint.BLUEPRINT_PACKAGES_DIR))
      .filter(name => statSync(join(REPO_ROOT, blueprint.BLUEPRINT_PACKAGES_DIR, name)).isDirectory())
      .sort();
    const listed = blueprint.packageGroups.flatMap(g => g.packages).sort();
    expect(listed).toEqual(onDisk);
    expect(blueprint.packageGroups.length).toBeGreaterThanOrEqual(4);
    expect(blueprint.packageGroups.length).toBeLessThanOrEqual(6);
  });

  it('golden paths match the folders under blueprints/', () => {
    const onDisk = readdirSync(join(REPO_ROOT, blueprint.BLUEPRINT_TEMPLATES_DIR))
      .filter(name => statSync(join(REPO_ROOT, blueprint.BLUEPRINT_TEMPLATES_DIR, name)).isDirectory())
      .sort();
    expect(blueprint.goldenPaths.map(g => g.name).sort()).toEqual(onDisk);
  });

  it('figure sources exist', () => {
    for (const figure of Object.values(blueprint.blueprintFigures)) {
      expect(existsSync(join(REPO_ROOT, figure.drawio)), figure.drawio).toBe(true);
      expect(existsSync(join(REPO_ROOT, figure.drawio.replace(/\.drawio$/, '.svg')))).toBe(true);
    }
  });
});

describe('agent factory portal', () => {
  it('has an envelope table whose rows each carry a value and a source', () => {
    const labels = portal.portalFacts.map(row => row.label);
    expect(new Set(labels).size).toBe(labels.length);
    for (const label of [
      'Status',
      'Build validated',
      'Validated in',
      'How it was deployed',
      'Sign-in validated live',
      'Writes to a Workstream cell',
      'Reads',
      'API exposure',
      'Billed cost (opt-in)',
      'Release approval (opt-in)',
      'Change proposals (opt-in)',
      'Tenant-tag guard (opt-in)',
      'Tenant-tag guard: before it is attached or detached',
      'Live checks',
      'Runs not repeated on the published build',
      'Completion conditions',
    ]) {
      expect(labels, label).toContain(label);
    }
    for (const row of portal.portalFacts) {
      expect(row.fact.value.length, row.label).toBeGreaterThan(20);
      expect(row.fact.source?.file, row.label).toBeTruthy();
      expect(row.fact.source?.quote, row.label).toBeTruthy();
      expect(row.fact.notDocumented, row.label).toBeUndefined();
    }
  });

  it('states the bounds of the envelope: where, how deployed, which sign-in', () => {
    const value = (label: string): string => portal.portalFacts.find(row => row.label === label)?.fact.value ?? '';
    expect(value('Validated in')).toMatch(/nonproduction/);
    expect(value('How it was deployed')).toMatch(/operators/);
    expect(value('How it was deployed')).toMatch(/pipelines deployed no portal stage/);
    expect(value('Sign-in validated live')).toMatch(/Microsoft Entra ID is covered by unit and conformance tests and is not validated live/);
    expect(value('Writes to a Workstream cell')).toMatch(/^None, except incident containment/);
    expect(value('Completion conditions')).toMatch(/no reviewed pipeline deployment/);
    expect(value('Completion conditions')).toMatch(/no rollback and re-run/);
  });

  it('names the build each validation was made on, as the README, the guide and the latest record name it', () => {
    const value = (label: string): string => portal.portalFacts.find(row => row.label === label)?.fact.value ?? '';
    const published = portal.PORTAL_PUBLISHED_BUILD;
    const gateFirst = portal.PORTAL_GATE_FIRST_BUILD;
    const regression = portal.PORTAL_REGRESSION_BUILD;
    const finalGate = portal.PORTAL_FINAL_GATE_BUILD;
    const earlier = portal.PORTAL_EARLIER_BUILD;
    expect(new Set([published, gateFirst, regression, finalGate, earlier]).size).toBe(5);
    // The three documents name the same commit as the build that is published, and the same commit as the
    // build the final gate ran on. They are not one build: the build of the regression adds to the one of the
    // final gate, and the published build adds to the build of the regression.
    const readme = readRepoFile(blueprint.BLUEPRINT_README_PATH);
    const guide = readRepoFile(portal.PORTAL_GUIDE);
    const record = readRepoFile(portal.PORTAL_EVIDENCE_OPEN_ITEMS);
    expect(readme).toContain(`The build this branch publishes is the one made from commit \`${published}\``);
    expect(guide).toContain(`The build this guide describes is the one made from commit \`${published}\``);
    expect(record).toContain(`the build of commit \`${published}\`, which this record`);
    for (const document of [readme, guide, record]) {
      expect(document).toContain(`The final gate ran on the build of commit \`${finalGate}\``);
    }
    // The record has a section of its own for the regression, on the build it was repeated on, and one for the
    // gate that was run on the published build.
    expect(portal.PORTAL_REGRESSION_HEADING).toContain(`\`${regression}\``);
    expect(record).toContain(`\n## ${portal.PORTAL_REGRESSION_HEADING}\n`);
    expect(portal.PORTAL_GATE_HEADING).toContain(`\`${published}\``);
    expect(record).toContain(`\n## ${portal.PORTAL_GATE_HEADING}\n`);
    // The gate was first run on the build of one commit earlier, where three checks failed. The README and the
    // guide name that commit, and the row of the live checks does not pass it over.
    for (const document of [readme, guide]) {
      expect(document).toContain(`The same gate was first run that day on the build of commit \`${gateFirst}\``);
    }
    expect(value('Live checks')).toContain(`The same gate was first run that day on the build of commit ${gateFirst}`);
    expect(value('Live checks')).toMatch(/three checks of the six modules failed on it/);
    expect(value('Live checks')).toContain(`and not on ${gateFirst}.`);
    // Every row that says something was validated, or passed, names the three builds: the one of the final gate,
    // the one of the regression and the published one, on each of which the run was repeated or was not.
    for (const label of [
      'Build validated',
      'Sign-in validated live',
      'Billed cost (opt-in)',
      'Release approval (opt-in)',
      'Change proposals (opt-in)',
      'Live checks',
      'Runs not repeated on the published build',
    ]) {
      expect(value(label), label).toContain(finalGate);
      expect(value(label), label).toContain(regression);
      expect(value(label), label).toContain(published);
    }
    expect(value('Build validated')).toContain(`The build made from commit ${published}.`);
    expect(value('Build validated')).toMatch(/Its validation has three parts, on three builds/);
    expect(value('Build validated')).toContain(`The final gate ran on the build of commit ${finalGate}`);
    expect(value('Build validated')).toContain(`The build of ${regression} adds `);
    expect(value('Build validated')).toMatch(/the regression was repeated on it/);
    expect(value('Build validated')).toContain(`The build of ${published} adds to it `);
    expect(value('Build validated')).toMatch(/and the gate was run on it/);
    expect(value('Build validated')).toMatch(/only as far as the code that run exercises did not change/);
    // A run of the final gate or of the regression is not said of the published build, and the gate is said of it.
    expect(value('Live checks')).toContain(`On the build of commit ${finalGate}: `);
    expect(value('Live checks')).toContain(`On the build of commit ${regression} the same modules ran again`);
    expect(value('Live checks')).toContain(`On the build of commit ${published} the same modules ran again`);
    // Release approval passed 11 of 11 on the build of the regression. On the published build it ran twice against
    // the fixture, with other counts, and the row says what those runs do not show.
    const release = value('Release approval (opt-in)');
    expect(release).toContain(`On the build of commit ${regression} the release approval module passed 11 of 11 again`);
    expect(release).not.toContain(`On the build of commit ${published} the release approval module passed 11 of 11`);
    expect(release).toContain(`On the build of commit ${published} the module ran twice against the fixture, which holds no canary`);
    expect(release).toMatch(/it passed 12 checks and 1 was skipped/);
    expect(release).toMatch(/it passed 10 checks and 3 were skipped/);
    expect(release).toMatch(/These runs show no Workload pipeline of the Blueprint and no canary/);
    // A run that was not repeated on the published build is named as such.
    expect(value('Sign-in validated live')).toContain(
      `commits ${earlier} and ${finalGate}; that run was not repeated on ${regression} or on ${published}`,
    );
    expect(value('Runs not repeated on the published build')).toContain(
      `commit ${earlier} and not repeated on ${finalGate}, on ${regression} or on ${published}`,
    );
    expect(value('Runs not repeated on the published build')).toContain(
      `One run of ${finalGate} was not repeated on ${regression} or on ${published}`,
    );
    expect(value('Runs not repeated on the published build')).toContain(`One run of ${regression} was not repeated on ${published}`);
    // No row attributes a run to a release in words.
    for (const row of portal.portalFacts) expect(row.fact.value, row.label).not.toMatch(/\b(?:on|in|to) this release\b/i);
  });

  it('states the three further opt-ins, what was validated of each, and that the tenant-tag guard was validated attached once', () => {
    const value = (label: string): string => portal.portalFacts.find(row => row.label === label)?.fact.value ?? '';
    expect(value('Status')).toMatch(/billed cost, release approval and change proposals are opt-ins of their own/);
    expect(value('Billed cost (opt-in)')).toMatch(/no request to the portal reaches AWS Cost Explorer/);
    expect(value('Billed cost (opt-in)')).toMatch(/An allocation by tag is not validated/);
    expect(value('Release approval (opt-in)')).toMatch(/The pipeline deploys/);
    expect(value('Release approval (opt-in)')).toMatch(/against a fixture pipeline that deploys nothing, and not on a Workload pipeline/);
    expect(value('Change proposals (opt-in)')).toMatch(/An approval yields a change descriptor and nothing else/);
    expect(value('Change proposals (opt-in)')).toMatch(/for the addition of a tool/);
    expect(value('A change that starts in the portal')).toMatch(/holds no repository credential and opens no pull request/);
    // The guard: its statements corrected to the measured set, and validated attached as a service control policy,
    // once, with the figures of that run and the commit of the statements and of the portal. The row says so once.
    const guard = value('Tenant-tag guard (opt-in)');
    const attachedWith = portal.PORTAL_REGRESSION_BUILD;
    expect(guard).toMatch(/measured four times as the identity policy of probe roles/);
    expect(guard).toMatch(/corrected to the set of the fourth measurement: ten statements, 3,773 characters as one policy/);
    expect(guard).toContain(
      `With the statements of commit ${attachedWith} the guard was then validated attached as a service control policy, once, for 37 minutes 6 seconds, to one shared account in eu-west-1`,
    );
    expect(guard.match(/validated attached|not been validated|not validated|not been attached/g)).toEqual(['validated attached']);
    for (const figure of [
      /none of 175 steps of the matrix differed/,
      /203 of the 205 cases/,
      /each of the 93 refusals named the policy/,
      /all 255 other spellings of the tag key were refused/,
      /767 untag requests by another tenant after a create or an assignment were refused/,
      /a deployment through AWS CloudFormation under an execution role without a tenant tag passed/,
      /the limit of a session tag is as the guide states it/,
      /sent 202 untag requests for its own tag: 83 were refused while authorization did not yet see the tag, and 119 passed once it did/,
      /verified at its read 14 minutes 14 seconds after the attachment and as not found at its read 30 seconds after the detachment/,
      /its shared accounts module passed 4 of 4 with each expectation/,
    ]) {
      expect(guard).toMatch(figure);
    }
    expect(guard).toContain(`The portal of the build of commit ${attachedWith} reported`);
    // What to know before the guard is attached or detached: three measured things, the two figures of the tag's lag
    // where the row lists measurements, and five minutes where it says what to do.
    const before = value('Tenant-tag guard: before it is attached or detached');
    expect(before).toMatch(/keeps its earlier answer from Amazon Bedrock AgentCore for 300 seconds from its first request/);
    expect(before).toMatch(/while a new session has the new answer within seconds/);
    expect(before).toMatch(/up to 292\.6 seconds after it in that run and 244\.5 seconds in the fourth measurement/);
    expect(before).toMatch(/: leave five minutes\./);
    expect(before).toMatch(/refused as AccessDenied with no message, so a watch for refusals by the guard must not look for the policy's name/);
    // What is still not proven is the first item of the list, and it no longer says that the attachment is. Nor does
    // it list the removal of a tag by the resource's own tenant, which the attachment run measured.
    const open = portal.portalNotValidated[0];
    expect(open.id).toBe('tenant-tag-guard-beyond-one-attachment');
    expect(open.text).toMatch(/^The tenant-tag guard beyond the one attachment that was run: /);
    for (const item of [
      /any Region other than eu-west-1/,
      /how soon a new session is bound after an attachment/,
      /an attachment that stays in an account with real tenant deployments/,
      /a harness and IAM users beyond the cases that were sent/,
      /an attachment through the management stage itself/,
    ]) {
      expect(open.text).toMatch(item);
    }
    expect(open.text).not.toMatch(/the resource's own tenant/);
    expect(open.text).toMatch(/attached once, to one shared account, for 37 minutes 6 seconds/);
    // No text of the section still says that the guard is not to be attached, that its attachment is not validated,
    // that a run was held, or that one follows.
    const section = JSON.stringify([portal.portalFacts, portal.portalNotValidated]);
    expect(section).not.toMatch(/not to be attached|Do not attach/);
    expect(section).not.toMatch(/attachment has not been validated|has not been attached to any account/);
    expect(section).not.toMatch(/held before anything was attached|attached follows|attaches (?:it|the guard) follows/);
    // In what the section says, 244.5 is given once and beside 292.6, as the earlier of two measurements.
    const said = [...portal.portalFacts.map(row => row.fact.value), ...portal.portalNotValidated.map(item => item.text)].join(' ');
    expect(said.match(/244\.5/g)).toHaveLength(1);
    expect(said.match(/292\.6/g)).toHaveLength(1);
  });

  it('rules and not-validated items have unique ids and a quoted source each', () => {
    for (const list of [portal.portalRules, portal.portalNotValidated]) {
      const ids = list.map(item => item.id);
      expect(new Set(ids).size).toBe(ids.length);
      for (const item of list) {
        expect(item.sources.length, item.id).toBeGreaterThan(0);
        for (const source of item.sources) expect(source.quote, item.id).toBeTruthy();
      }
    }
    expect(portal.portalRules.length).toBeGreaterThanOrEqual(6);
  });

  it('lists what the latest evidence record lists as not validated, item for item and in its order', () => {
    const record = readRepoFile(portal.PORTAL_EVIDENCE_OPEN_ITEMS).split(/\r?\n/);
    const start = record.indexOf(`## ${portal.PORTAL_NOT_VALIDATED_HEADING}`);
    expect(start).toBeGreaterThan(-1);
    // The first list under the heading: bullets at column zero, wrapped lines indented, until other text.
    const bullets: string[] = [];
    for (const line of record.slice(start + 1)) {
      if (line.startsWith('- ')) bullets.push(line);
      else if (bullets.length > 0 && line.trim() !== '' && !line.startsWith(' ')) break;
    }
    expect(bullets.length).toBeGreaterThan(0);
    expect(portal.portalNotValidated.map(item => item.id)).toHaveLength(bullets.length);
    bullets.forEach((bullet, index) => {
      const item = portal.portalNotValidated[index];
      const quote = item.sources[0].quote ?? '';
      expect(item.sources[0].heading, item.id).toBe(portal.PORTAL_NOT_VALIDATED_HEADING);
      expect(quote.length, item.id).toBeGreaterThan(0);
      expect(bullet.startsWith(quote), `${item.id} quotes the start of the record's item: ${bullet}`).toBe(true);
    });
  });

  it('links pages that the doc index renders', () => {
    for (const id of [portal.PORTAL_GUIDE_DOC_ID, ...portal.PORTAL_EVIDENCE_DOC_IDS]) {
      const doc = docById(id);
      expect(doc, id).toBeDefined();
      expect(doc?.project, id).toBe('blueprint');
      expect(existsSync(join(REPO_ROOT, doc?.sourcePath ?? 'missing')), id).toBe(true);
    }
    expect(docById(portal.PORTAL_GUIDE_DOC_ID)?.sourcePath).toBe(portal.PORTAL_GUIDE);
    expect(statSync(join(REPO_ROOT, portal.PORTAL_APPS_DIR)).isDirectory()).toBe(true);
    // The fragment the page links to is the GitHub-style id of the README heading.
    expect(portal.PORTAL_ENVELOPE_ANCHOR).toBe(
      portal.PORTAL_ENVELOPE_HEADING.toLowerCase()
        .replace(/[^a-z0-9 -]/g, '')
        .replace(/ /g, '-'),
    );
    expect(markdownHeadings(readRepoFile(blueprint.BLUEPRINT_README_PATH))).toContain(portal.PORTAL_ENVELOPE_HEADING);
  });
});

describe('agent factory portal: what it is for, its roles and the drawn views', () => {
  const guide = readRepoFile(portal.PORTAL_GUIDE).split(/\r?\n/);

  /** The cells of the rows of the table under a heading of the guide, without the two header rows. */
  function tableUnder(heading: string): string[][] {
    const start = guide.indexOf(`## ${heading}`);
    expect(start, heading).toBeGreaterThan(-1);
    const rows: string[][] = [];
    for (let index = start + 1; index < guide.length && !guide[index].startsWith('## '); index += 1) {
      const line = guide[index];
      if (!line.startsWith('| ')) {
        if (rows.length > 0) break;
        continue;
      }
      rows.push(line.slice(2, -2).split(' | '));
    }
    return rows.slice(2);
  }

  it("lists the roles of the guide's table, in its order, each with its persona and what it reads", () => {
    const rows = tableUnder('Personas and roles');
    expect(rows.length).toBe(7);
    expect(portal.portalRoles.map(role => [role.id, role.persona, role.reads])).toEqual(
      rows.map(([role, persona, , reads]) => [role.replace(/`/g, ''), persona, reads.replace(/`/g, '')]),
    );
    for (const role of portal.portalRoles) {
      expect(role.source.heading, role.id).toBe('Personas and roles');
      expect(role.source.quote?.startsWith(`| \`${role.id}\` | ${role.persona} |`), role.id).toBe(true);
    }
  });

  it('says what a role may decide only from a row of the guide that names the role', () => {
    const labels = Object.keys(portal.PORTAL_OPT_IN_LABELS);
    for (const role of portal.portalRoles) {
      const optIns = role.decisions.map(decision => decision.optIn);
      expect(new Set(optIns).size, role.id).toBe(optIns.length);
      for (const decision of role.decisions) {
        expect(labels, `${role.id} ${decision.optIn}`).toContain(decision.optIn);
        expect(decision.text.endsWith('.'), `${role.id} ${decision.optIn}`).toBe(true);
        expect(decision.sources.length, `${role.id} ${decision.optIn}`).toBeGreaterThan(0);
        for (const source of decision.sources) {
          expect(source.heading, `${role.id} ${decision.optIn}`).toBe('What each role may decide');
          expect(source.quote, `${role.id} ${decision.optIn}`).toContain(`\`${role.id}\``);
        }
      }
    }
    // Two roles decide nothing with any opt-in, and the page says so instead of leaving a gap.
    expect(portal.portalRoles.filter(role => role.decisions.length === 0).map(role => role.id)).toEqual(['finops', 'readonly']);
    // Every opt-in gives at least one role a decision.
    for (const optIn of labels) {
      expect(portal.portalRoles.some(role => role.decisions.some(decision => decision.optIn === optIn)), optIn).toBe(true);
    }
  });

  it('does not say that every role reads the whole fleet', () => {
    const central = portal.portalRoles.filter(role => role.reads === 'The fleet');
    expect(central.map(role => role.id)).toEqual(['platform', 'security', 'sre', 'finops']);
    expect(portal.portalPurpose.text).toContain('the four central roles read the fleet');
    expect(portal.portalPurpose.text).toContain('every other role reads the tenants its groups hold');
    expect(portal.portalPurpose.text).not.toMatch(/\b(?:everyone|every role|anyone) (?:reads|sees)\b/i);
  });

  it('shows first three of the rules the full list carries, word for word', () => {
    expect(new Set(portal.PORTAL_RULES_FIRST).size).toBe(3);
    const first = portal.portalRulesFirst();
    expect(first.map(rule => rule.id)).toEqual([...portal.PORTAL_RULES_FIRST]);
    for (const rule of first) {
      // The same object, so the two places cannot drift apart.
      expect(portal.portalRules).toContain(rule);
    }
  });

  it('draws three views from what the guide lists, and calls them illustrations', () => {
    expect(portal.portalViews.map(view => view.id)).toEqual(['inventory', 'access', 'release']);
    for (const view of portal.portalViews) {
      expect(view.sources.length, view.id).toBeGreaterThan(0);
      for (const source of view.sources) expect(source.quote, view.id).toBeTruthy();
      expect(view.parts.length, view.id).toBeGreaterThan(0);
      const names = view.parts.flatMap(part => part.lines.map(line => line.name));
      expect(new Set(names).size, view.id).toBe(names.length);
      for (const part of view.parts) expect(part.lines.length, `${view.id} ${part.title}`).toBeGreaterThan(0);
    }
    expect(portal.portalViewsNote).toMatch(/^Each drawing is an illustration\./);
    expect(portal.portalViewsNote).toContain('is not a picture of a running portal');
  });

  it("names the states, the flags and the risk levels as the guide's inventory section does", () => {
    const inventory = portal.portalViews.find(view => view.id === 'inventory');
    const part = (title: string) => inventory?.parts.find(entry => entry.title === title);
    const states = tableUnder('Inventory and risk level');
    expect(part('State')?.lines.map(line => [line.name, line.meaning])).toEqual(states.map(([state, meaning]) => [state, meaning]));

    const text = guide.join('\n');
    const flags = /Each agent carries five flags, each true, false or unknown: ([^.]+)\./.exec(text)?.[1] ?? '';
    // "ownerless (no owner group, or ...)": what stands in brackets explains a flag and is not one.
    const flagNames = flags.replace(/ \([^)]*\)/g, '').split(', ');
    expect(part('Flags')?.lines.map(line => line.name.toLowerCase())).toEqual(flagNames);
    expect(flagNames).toHaveLength(5);

    const levels = /The risk level \(([^)]+)\) is not a score\./.exec(text)?.[1] ?? '';
    expect(part('Risk level')?.lines.map(line => line.name.toLowerCase())).toEqual(levels.split(', '));
    // Short names stand side by side in the drawing; a line with a meaning does not.
    for (const view of portal.portalViews) {
      for (const entry of view.parts) {
        if (entry.compact) expect(entry.lines.every(line => line.meaning === undefined), entry.title).toBe(true);
      }
    }
  });
});

describe('gateway policies', () => {
  const policyDir = join(REPO_ROOT, gateway.GATEWAY_POLICIES_DIR);
  const cedarFiles = readdirSync(policyDir)
    .filter(name => name.endsWith('.cedar'))
    .map(name => name.replace(/\.cedar$/, ''))
    .sort();
  const manifest = JSON.parse(readFileSync(join(REPO_ROOT, gateway.GATEWAY_MANIFEST), 'utf8')) as {
    validationMode: string;
    policies: { name: string }[];
    disabledPolicies: { name: string }[];
  };

  it('has one purpose line per .cedar file', () => {
    expect(gateway.policyPurposes.map(p => p.name).sort()).toEqual(cedarFiles);
  });

  it('active flags match manifest.json', () => {
    const active = new Set(manifest.policies.map(p => p.name));
    const disabled = new Set(manifest.disabledPolicies.map(p => p.name));
    for (const purpose of gateway.policyPurposes) {
      expect(active.has(purpose.name) || disabled.has(purpose.name), `${purpose.name} is in the manifest`).toBe(true);
      expect(purpose.active, `${purpose.name} active flag`).toBe(active.has(purpose.name));
    }
    expect(manifest.validationMode).toBe('IGNORE_ALL_FINDINGS');
  });

  it('every statement of the featured policy has exactly one note, in file order', () => {
    const text = readFileSync(join(policyDir, gateway.FEATURED_POLICY_FILE), 'utf8');
    const statements = gateway.splitCedarStatements(text);
    expect(statements.length).toBe(gateway.featuredPolicyNotes.length);
    statements.forEach((statement, index) => {
      const note = gateway.featuredPolicyNotes[index];
      expect(note.effect, `statement ${index + 1} effect`).toBe(statement.effect);
      expect(note.action, `statement ${index + 1} action`).toBe(statement.action);
    });
    const keys = gateway.featuredPolicyNotes.map(n => `${n.effect}:${n.action}`);
    expect(new Set(keys).size).toBe(keys.length);
  });

  it('demo table has queries A to F', () => {
    expect(gateway.demoQueries.map(q => q.id)).toEqual(['A', 'B', 'C', 'D', 'E', 'F']);
    expect(gateway.requestFlow).toHaveLength(6);
    expect(gateway.claims.filter(c => c.reachesCedar).map(c => c.claim)).toEqual(['sub', 'username', 'scope']);
    expect(gateway.claims.filter(c => !c.reachesCedar).map(c => c.claim)).toEqual(['email', 'custom:role']);
  });
});

describe('workshop and self-service content', () => {
  it('lists the five workshop modules', () => {
    expect(workshop.workshopModules.map(m => m.name)).toEqual(['Module 1', 'Module 2', 'Module 3a', 'Module 3b', 'Module 4']);
  });

  it('describes three LiteLLM shapes and links the rendered README anchor', () => {
    expect(selfService.liteLlmShapes).toHaveLength(3);
    expect(selfService.BRING_YOUR_OWN_LITELLM_ANCHOR).toBe('bring-your-own-litellm');
    expect(existsSync(join(REPO_ROOT, selfService.selfServiceFigures.architecture.drawio))).toBe(true);
    expect(existsSync(join(REPO_ROOT, selfService.MCP_CATALOG_PATH))).toBe(true);
  });
});

describe('project content copy rules', () => {
  const files = readdirSync(DIR)
    .filter(name => name.endsWith('.ts') && !name.endsWith('.test.ts'))
    .sort();

  // Patterns are assembled from pieces so this file never contains the banned text.
  const banned: Array<[string, RegExp]> = [
    ['em-dash character (U+2014)', /\u2014/],
    ['publication-status phrase', new RegExp(['not', 'yet', 'published'].join(' '), 'i')],
    ['copy-of-another-repo word (m...)', new RegExp('mir' + 'ror', 'i')],
    ['copy-of-another-repo word (u...)', new RegExp('up' + 'stream', 'i')],
    ['other repository slug', new RegExp('low' + 'code', 'i')],
  ];

  it.each(files)('%s contains no banned text', file => {
    const text = readFileSync(join(DIR, file), 'utf8');
    for (const [label, pattern] of banned) {
      const match = pattern.exec(text);
      expect(
        match,
        `${file} contains ${label} near: ${match ? text.slice(Math.max(0, match.index - 40), match.index + 40) : ''}`,
      ).toBeNull();
    }
  });

  it('workshop track names do not appear outside the workshop module', () => {
    const trackNames = /Fast Path|Build the Platform|Full Journey/;
    for (const file of files.filter(f => !f.startsWith('workshop'))) {
      expect(trackNames.test(readFileSync(join(DIR, file), 'utf8')), file).toBe(false);
    }
  });
});

describe('evidence', () => {
  it('every project has an intro, a sourced live statement and at least two sourced items with unique ids', () => {
    for (const [id, block] of Object.entries(evidence.evidence)) {
      expect(block.intro.length, id).toBeGreaterThan(20);
      expect(block.live.text.length, id).toBeGreaterThan(20);
      expect(block.live.sources.length, id).toBeGreaterThan(0);
      expect(block.items.length, id).toBeGreaterThanOrEqual(2);
      const ids = block.items.map(item => item.id);
      expect(new Set(ids).size, id).toBe(ids.length);
      for (const item of block.items) {
        expect(item.sources.length, `${id} ${item.id}`).toBeGreaterThan(0);
        expect(item.proves.length, `${id} ${item.id}`).toBeGreaterThan(20);
        if (item.list) expect(item.list.length, `${id} ${item.id}`).toBeGreaterThan(1);
      }
    }
  });

  it('every command line is a verbatim line of one of the cited files', () => {
    for (const [id, block] of Object.entries(evidence.evidence)) {
      for (const item of block.items) {
        if (!item.command) continue;
        const texts = [...new Set(item.sources.flatMap(source => (source.file ? [source.file] : [])))].map(readRepoFile);
        for (const line of item.command.split('\n').filter(line => line.trim().length > 0)) {
          expect(texts.some(text => text.includes(line)), `${id} ${item.id}: ${line}`).toBe(true);
        }
      }
    }
  });

  it('list entries are verbatim lines of one of the cited files', () => {
    for (const [id, block] of Object.entries(evidence.evidence)) {
      for (const item of block.items) {
        if (!item.list) continue;
        const texts = [...new Set(item.sources.flatMap(source => (source.file ? [source.file] : [])))].map(readRepoFile);
        for (const entry of item.list) {
          expect(texts.some(text => text.includes(entry)), `${id} ${item.id}: ${entry}`).toBe(true);
        }
      }
    }
  });
});

describe('what it is', () => {
  it('kept plus dropped bullets are exactly the project feature bullets, each kept bullet with a source', () => {
    for (const project of projects) {
      const items = whatItIs.whatItIs[project.id];
      const kept = items.map(item => item.text);
      const dropped = whatItIs.droppedFeatures[project.id] ?? [];
      expect([...kept, ...dropped].sort(), project.id).toEqual([...project.features].sort());
      for (const item of items) expect(item.sources.length, `${project.id}: ${item.text}`).toBeGreaterThan(0);
    }
  });

  it('the blueprint bullets no longer all point at 10.1', () => {
    const headings = whatItIs.whatItIs.blueprint.flatMap(item => item.sources.map(source => source.heading ?? source.file));
    expect(new Set(headings).size).toBeGreaterThan(1);
  });
});
