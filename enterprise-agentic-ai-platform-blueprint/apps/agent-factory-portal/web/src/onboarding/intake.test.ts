// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
/// <reference types="node" />
import { existsSync, readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import type { GoldenPathCatalog } from '../api/client';
import { DATA_CLASSIFICATIONS, LENGTHS, PATTERNS, RISK_CLASSES, draftFromIntake, validateDraft } from '../actions/governanceSchema';
import { DEFAULT_ONBOARDING_PATH_TEMPLATE, parseOnboardingRepository, type OnboardingRepository } from '../config/runtimeConfig';
import pageSrc from './Onboarding.tsx?raw';
import intakeSrc from './intake.ts?raw';
import {
  EMPTY_ONBOARDING,
  GOLDEN_PATH_NAME_HINT,
  GOLDEN_PATH_VERSION_HINT,
  MAX_PULL_REQUEST_URL_LENGTH,
  NOTHING_CREATED_NOTE,
  ONBOARDING_DATA_CLASSIFICATIONS,
  ONBOARDING_LENGTHS,
  ONBOARDING_PATTERNS,
  ONBOARDING_RISK_CLASSES,
  ONBOARDING_SCHEMA,
  ONBOARDING_STATE_KEY,
  PULL_REQUEST_LINK_NOTE,
  SCAFFOLD_KINDS,
  buildOnboarding,
  catalogKind,
  descriptorPath,
  effectiveWorkstreamId,
  pullRequestLinkNote,
  pullRequestUrl,
  shellWord,
  utcSeconds,
  validateOnboarding,
  type OnboardingDraft,
} from './intake';

const CATALOG: GoldenPathCatalog = {
  paths: [
    {
      name: 'agenticai-task-agent',
      title: 'Task agent',
      framework: 'strands',
      kind: 'task',
      versions: [
        { version: '0.9.0', status: 'unsupported', supported_until: '2026-01-31' },
        { version: '1.0.0', status: 'supported', supported_until: null, latest: true },
      ],
    },
    { name: 'agenticai-multi-agent', framework: 'strands', kind: 'multi-agent', versions: [{ version: '1.0.0', status: 'deprecated' }] },
  ],
};

const DRAFT: OnboardingDraft = {
  tenantId: 'retail',
  agentId: 'returns-helper',
  workstreamId: '',
  goldenPathName: 'agenticai-task-agent',
  goldenPathVersion: '1.0.0',
  kind: '',
  ownerGroup: 'retail-agents',
  costCentre: 'CC-1042',
  businessPurpose: 'Answers questions about returns.\nUses the order system.',
  riskClass: 'limited',
  dataClassification: 'internal',
};

const REPO: OnboardingRepository = {
  provider: 'github',
  webUrl: 'https://github.example.com/example-org/agent-onboarding',
  branch: 'main',
  pathTemplate: 'onboarding/{tenantId}/{agentId}.json',
};

const NOW = new Date('2026-11-29T10:15:00.000Z');
const build = (draft = DRAFT, catalog: GoldenPathCatalog | null = CATALOG, repo: OnboardingRepository | null = REPO) =>
  buildOnboarding(draft, catalog, repo, { requestedBy: 'Alex Example', now: NOW });

describe('validateOnboarding', () => {
  it('accepts a complete request', () => {
    expect(validateOnboarding(DRAFT, CATALOG)).toEqual({});
  });

  it('requires every field except the workstream id', () => {
    expect(Object.keys(validateOnboarding(EMPTY_ONBOARDING, CATALOG)).sort()).toEqual(
      ['agentId', 'businessPurpose', 'costCentre', 'dataClassification', 'goldenPathName', 'goldenPathVersion', 'kind', 'ownerGroup', 'riskClass', 'tenantId'].sort(),
    );
  });

  it('holds the identifiers to the patterns of the scaffolding command', () => {
    expect(validateOnboarding({ ...DRAFT, tenantId: '1retail' }, CATALOG).tenantId).toBeDefined();
    expect(validateOnboarding({ ...DRAFT, agentId: 'Returns' }, CATALOG).agentId).toBeDefined();
    expect(validateOnboarding({ ...DRAFT, agentId: 'a'.repeat(32) }, CATALOG).agentId).toBeDefined();
    expect(validateOnboarding({ ...DRAFT, agentId: 'a'.repeat(31) }, CATALOG)).toEqual({});
    expect(validateOnboarding({ ...DRAFT, workstreamId: 'retail_ws' }, CATALOG).workstreamId).toBeDefined();
    expect(validateOnboarding({ ...DRAFT, workstreamId: 'retail-ws' }, CATALOG)).toEqual({});
  });

  it('uses the tenant id as the workstream id, and asks for one when the tenant id is too long for it', () => {
    expect(effectiveWorkstreamId(DRAFT)).toBe('retail');
    expect(effectiveWorkstreamId({ ...DRAFT, workstreamId: ' retail-ws ' })).toBe('retail-ws');
    const long = { ...DRAFT, tenantId: 'retail-europe-central-1' };
    expect(validateOnboarding(long, CATALOG).workstreamId).toContain('too long');
    expect(validateOnboarding({ ...long, workstreamId: 'retail-eu' }, CATALOG)).toEqual({});
  });

  it('refuses a version whose support has ended, and accepts a deprecated one', () => {
    expect(validateOnboarding({ ...DRAFT, goldenPathVersion: '0.9.0' }, CATALOG).goldenPathVersion).toBe(
      'This version is no longer supported. Choose a supported version.',
    );
    expect(validateOnboarding({ ...DRAFT, goldenPathName: 'agenticai-multi-agent', goldenPathVersion: '1.0.0' }, CATALOG)).toEqual({});
  });

  it('refuses a version that the catalog announces for a later day, and accepts it from that day on', () => {
    // What an API that does not look at the release date sends: the announced version is "supported" and "latest".
    const announced: GoldenPathCatalog = {
      generated_at: '2026-11-29T10:15:00Z',
      paths: [
        {
          name: 'agenticai-task-agent',
          kind: 'task',
          versions: [
            { version: '1.1.0', released: '2026-09-01', status: 'supported' },
            { version: '2.0.0', released: '2027-03-01', status: 'supported', latest: true },
          ],
        },
      ],
    };
    const ahead = { ...DRAFT, goldenPathVersion: '2.0.0' };
    expect(validateOnboarding(ahead, announced).goldenPathVersion).toBe('This version is not released yet. Choose a released version.');
    // The day is the one the catalog was made on, not the browser's.
    expect(validateOnboarding(ahead, announced, new Date('2031-01-01T00:00:00Z')).goldenPathVersion).toBeDefined();
    // The twins: the released version of the same path, and the announced one once its day has come.
    expect(validateOnboarding({ ...DRAFT, goldenPathVersion: '1.1.0' }, announced)).toEqual({});
    expect(validateOnboarding(ahead, { ...announced, generated_at: '2027-03-01T00:00:00Z' })).toEqual({});
    // A catalog that names no day is read on the day of the clock given.
    const undated = { paths: announced.paths };
    expect(validateOnboarding(ahead, undated, new Date('2026-11-29T10:15:00Z')).goldenPathVersion).toBe(
      'This version is not released yet. Choose a released version.',
    );
    expect(validateOnboarding(ahead, undated, new Date('2027-03-01T00:00:00Z'))).toEqual({});
  });

  it('refuses a golden path or a version the catalog does not list', () => {
    expect(validateOnboarding({ ...DRAFT, goldenPathName: 'in-house', kind: 'task' }, CATALOG).goldenPathName).toBe('Choose a golden path from the catalog.');
    expect(validateOnboarding({ ...DRAFT, goldenPathVersion: '9.9.9' }, CATALOG).goldenPathVersion).toBe(
      'Choose a version the catalog lists for this golden path.',
    );
  });

  it('takes the golden path as free text when there is no catalog, and then needs the kind', () => {
    const free = { ...DRAFT, goldenPathName: 'in-house', goldenPathVersion: '2.0.0' };
    expect(validateOnboarding(free, null).kind).toBe('Choose the kind of agent to scaffold.');
    expect(validateOnboarding({ ...free, kind: 'chatbot' }, null)).toEqual({});
    expect(validateOnboarding({ ...free, kind: 'robot' }, null).kind).toBeDefined();
  });

  it('holds a golden path typed by hand to the form a catalog entry has', () => {
    const free = { ...DRAFT, kind: 'task' };
    for (const name of ['in house', '-path', '.hidden', 'path;rm', 'a`b', 'a/b', "it's"]) {
      expect(validateOnboarding({ ...free, goldenPathName: name }, null).goldenPathName).toBe(GOLDEN_PATH_NAME_HINT);
    }
    for (const version of ['2.0 beta', '-1.0', 'v1/2', "1'0", '+1']) {
      expect(validateOnboarding({ ...free, goldenPathVersion: version }, null).goldenPathVersion).toBe(GOLDEN_PATH_VERSION_HINT);
    }
    // Twins: what a catalog could list is accepted.
    for (const [name, version] of [['in-house', '2.0.0'], ['a', '1'], ['In.House_2', '1.0.0-rc.1+build.5'], ['1st-path', 'v2_1']]) {
      expect(validateOnboarding({ ...free, goldenPathName: name, goldenPathVersion: version }, null)).toEqual({});
    }
    // Too long is said as too long, not as a wrong character.
    expect(validateOnboarding({ ...free, goldenPathName: 'a'.repeat(129) }, null).goldenPathName).toContain('128 characters or fewer');
    expect(validateOnboarding({ ...free, goldenPathVersion: '1'.repeat(65) }, null).goldenPathVersion).toContain('64 characters or fewer');
  });

  it('checks the lengths and the two classes', () => {
    expect(validateOnboarding({ ...DRAFT, businessPurpose: 'x'.repeat(2001) }, CATALOG).businessPurpose).toContain('2000 characters or fewer');
    expect(validateOnboarding({ ...DRAFT, riskClass: 'extreme' }, CATALOG).riskClass).toBe('Choose a risk class.');
    expect(validateOnboarding({ ...DRAFT, dataClassification: '' }, CATALOG).dataClassification).toBe('Choose a data classification.');
  });
});

describe('catalogKind', () => {
  it('takes the kind from the catalog only when it is one the command scaffolds', () => {
    expect(catalogKind(CATALOG, 'agenticai-task-agent')).toBe('task');
    expect(catalogKind(CATALOG, 'agenticai-multi-agent')).toBe('multi-agent');
    expect(catalogKind({ paths: [{ name: 'x', kind: 'robot', versions: [] }] }, 'x')).toBeNull();
    expect(catalogKind(CATALOG, 'unknown')).toBeNull();
    expect(catalogKind(null, 'agenticai-task-agent')).toBeNull();
  });
});

describe('buildOnboarding', () => {
  it('builds the descriptor with every field, in the order of the file', () => {
    const { descriptor, descriptorJson } = build();
    expect(descriptor).toEqual({
      schema: 'agenticai.agent-onboarding/1.0',
      tenantId: 'retail',
      agentId: 'returns-helper',
      workstreamId: 'retail',
      goldenPath: { name: 'agenticai-task-agent', version: '1.0.0' },
      kind: 'task',
      ownerGroup: 'retail-agents',
      costCentre: 'CC-1042',
      businessPurpose: 'Answers questions about returns.\nUses the order system.',
      riskClass: 'limited',
      dataClassification: 'internal',
      requestedBy: 'Alex Example',
      requestedAt: '2026-11-29T10:15:00Z',
    });
    expect(Object.keys(JSON.parse(descriptorJson))).toEqual([
      'schema', 'tenantId', 'agentId', 'workstreamId', 'goldenPath', 'kind', 'ownerGroup', 'costCentre',
      'businessPurpose', 'riskClass', 'dataClassification', 'requestedBy', 'requestedAt',
    ]);
    expect(JSON.parse(descriptorJson)).toEqual(descriptor);
    expect(descriptorJson.endsWith('}\n')).toBe(true);
  });

  it('gives the path from the deployment’s template, and the default path without a repository', () => {
    expect(build().path).toBe('onboarding/retail/returns-helper.json');
    expect(build().filename).toBe('returns-helper.json');
    expect(build(DRAFT, CATALOG, { ...REPO, pathTemplate: 'requests/{agentId}.onboarding.json' }).path).toBe('requests/returns-helper.onboarding.json');
    expect(build(DRAFT, CATALOG, null).path).toBe('onboarding/retail/returns-helper.json');
    expect(build(DRAFT, CATALOG, null).path).toBe(descriptorPath(DEFAULT_ONBOARDING_PATH_TEMPLATE, 'retail', 'returns-helper'));
    expect(descriptorPath('a/{tenantId}/{tenantId}-{agentId}.json', 't', 'a')).toBe('a/t/t-a.json');
  });

  it('writes the time of the request in UTC to the second, as the API writes its own', () => {
    expect(utcSeconds(new Date('2026-11-29T10:15:42.987Z'))).toBe('2026-11-29T10:15:42Z');
    expect(utcSeconds(new Date('2026-12-31T23:59:59.999-02:00'))).toBe('2027-01-01T01:59:59Z');
    expect(build().descriptor.requestedAt).toMatch(/^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$/);
  });

  it('gives the scaffolding command and the two publish arguments', () => {
    const result = build({ ...DRAFT, workstreamId: 'retail-ws' });
    expect(result.initCommand).toBe('agenticai init retail returns-helper --workstream retail-ws --kind task');
    expect(result.publishArguments).toBe('--golden-path-name agenticai-task-agent --golden-path-version 1.0.0');
  });

  it('quotes a free-text golden path so that the arguments stay one shell word each', () => {
    const result = build({ ...DRAFT, goldenPathName: "in house; rm -rf '$HOME'", goldenPathVersion: '2.0 beta', kind: 'chatbot' }, null);
    expect(result.publishArguments).toBe(`--golden-path-name 'in house; rm -rf '\\''$HOME'\\''' --golden-path-version '2.0 beta'`);
    expect(result.initCommand.endsWith('--kind chatbot')).toBe(true);
    expect(shellWord('agenticai-task-agent')).toBe('agenticai-task-agent');
    expect(shellWord('1.0.0-rc.1+build.5')).toBe('1.0.0-rc.1+build.5');
    expect(shellWord('')).toBe("''");
    // The same holds for the identifiers, should the function ever be given what the form refuses.
    const odd = build({ ...DRAFT, tenantId: 'a b', agentId: '$(id)', workstreamId: 'x;y' });
    expect(odd.initCommand).toBe("agenticai init 'a b' '$(id)' --workstream 'x;y' --kind task");
  });

  it('writes pull request text that lists the request, the next steps and the commands', () => {
    const { pullRequestText, pullRequestTitle } = build();
    expect(pullRequestTitle).toBe('Onboard agent retail/returns-helper');
    expect(pullRequestText).toContain('`onboarding/retail/returns-helper.json`');
    expect(pullRequestText).toContain('- Golden path: `agenticai-task-agent` version `1.0.0` (kind `task`)');
    // A line break in the purpose does not break the list.
    expect(pullRequestText).toContain('- Business purpose: Answers questions about returns. Uses the order system.');
    expect(pullRequestText).toContain('- Requested by: Alex Example at 2026-11-29T10:15:00Z');
    expect(pullRequestText).toContain('1. The Platform team reviews this pull request.');
    expect(pullRequestText).toContain('agenticai init retail returns-helper --workstream retail --kind task');
    expect(pullRequestText).toContain('The portal created nothing in any account and holds no repository credential.');
  });

  it('cannot close a code span of the pull request text with a free-text golden path', () => {
    const { pullRequestText } = build({ ...DRAFT, goldenPathName: 'a`b', goldenPathVersion: '1`0', kind: 'task' }, null);
    expect(pullRequestText).toContain("- Golden path: `a'b` version `1'0` (kind `task`)");
  });

  it('names nobody when the caller’s label is not known, instead of leaving the field out', () => {
    expect(buildOnboarding(DRAFT, CATALOG, null, { requestedBy: '  ', now: NOW }).descriptor.requestedBy).toBe('not known');
    expect(buildOnboarding(DRAFT, CATALOG, null, { requestedBy: 'x'.repeat(400), now: NOW }).descriptor.requestedBy).toHaveLength(ONBOARDING_LENGTHS.requestedBy);
  });

  it('hands the registration form the answers it can reuse, and nothing else', () => {
    const { registrationPrefill } = build();
    expect(registrationPrefill).toEqual({
      tenantId: 'retail',
      agentId: 'returns-helper',
      ownerGroup: 'retail-agents',
      costCentre: 'CC-1042',
      businessPurpose: 'Answers questions about returns.\nUses the order system.',
      riskClass: 'limited',
      dataClassification: 'internal',
      goldenPathName: 'agenticai-task-agent',
      goldenPathVersion: '1.0.0',
      framework: 'strands',
    });
    const draft = draftFromIntake(registrationPrefill)!;
    expect(draft.agentId).toBe('returns-helper');
    expect(draft.goldenPathVersion).toBe('1.0.0');
    // What the intake accepted, the registration form accepts too.
    expect(validateDraft(draft, null, NOW)).toEqual({});
  });
});

describe('the pull request link', () => {
  it('is absent without a repository, and the page then says to download', () => {
    const result = build(DRAFT, CATALOG, null);
    expect(result.pullRequestUrl).toBeNull();
    expect(result.pullRequestLink).toBe('no_repository');
    expect(PULL_REQUEST_LINK_NOTE.no_repository).toContain('Download the descriptor');
  });

  it('says why there is no link when the deployment names a repository that cannot be used', () => {
    const problem = 'onboardingRepository.webUrl: must be an https URL without credentials, query or fragment.';
    const note = pullRequestLinkNote('no_repository', [problem])!;
    expect(note).toContain('names a repository for onboarding descriptors, but its configuration cannot be used');
    expect(note).toContain(problem);
    expect(note).toContain('Download the descriptor');
    // Twins: no repository named at all, a link that is too long, and a link that is there.
    expect(pullRequestLinkNote('no_repository', [])).toBe(PULL_REQUEST_LINK_NOTE.no_repository);
    expect(pullRequestLinkNote('no_repository', undefined)).toBe(PULL_REQUEST_LINK_NOTE.no_repository);
    expect(pullRequestLinkNote('too_long', [problem])).toBe(PULL_REQUEST_LINK_NOTE.too_long);
    expect(pullRequestLinkNote(null, [problem])).toBeNull();
    expect(pageSrc).toContain('const linkNote = pullRequestLinkNote(result.pullRequestLink, repositoryProblems);');
  });

  it('opens the host’s new-file page on the branch, with the path and the descriptor encoded', () => {
    const result = build();
    expect(result.pullRequestLink).toBeNull();
    const url = new URL(result.pullRequestUrl!);
    expect(url.origin + url.pathname).toBe('https://github.example.com/example-org/agent-onboarding/new/main');
    expect([...url.searchParams.keys()]).toEqual(['filename', 'value']);
    expect(url.searchParams.get('filename')).toBe('onboarding/retail/returns-helper.json');
    expect(url.searchParams.get('value')).toBe(result.descriptorJson);
    // Nothing of the request is in the address unencoded.
    expect(result.pullRequestUrl).not.toContain(' ');
    expect(result.pullRequestUrl).not.toContain('\n');
    expect(result.pullRequestUrl).not.toContain('"');
  });

  it('offers no link for a configured address that is not exactly the repository page, and says why', () => {
    // What a hand-written configuration file can hold. A URL parser reads each as an owner and a
    // repository, and a link made from the text would open another page than the new-file page.
    for (const webUrl of [`${REPO.webUrl}?`, `${REPO.webUrl}#`, `${REPO.webUrl}%2f..%2f..`]) {
      expect(new URL(pullRequestUrl({ ...REPO, webUrl }, 'a.json', '{}')!).pathname).not.toBe('/example-org/agent-onboarding/new/main');
      const configured = parseOnboardingRepository({ provider: 'github', webUrl });
      expect(configured.repository).toBeUndefined();
      const result = build(DRAFT, CATALOG, configured.repository ?? null);
      expect(result.pullRequestUrl).toBeNull();
      expect(result.pullRequestLink).toBe('no_repository');
      const note = pullRequestLinkNote(result.pullRequestLink, configured.problems)!;
      expect(note).toContain('its configuration cannot be used');
      expect(note).toContain('onboardingRepository.webUrl');
    }
    // The twins: every address the configuration accepts gives the new-file page of that repository.
    for (const webUrl of [REPO.webUrl, `${REPO.webUrl}/`, 'https://github.example.com:8443/Example_Org/agent.onboarding-2']) {
      const configured = parseOnboardingRepository({ provider: 'github', webUrl, branch: 'intake/2026-q4' });
      expect(configured.problems).toEqual([]);
      const result = build(DRAFT, CATALOG, configured.repository!);
      expect(result.pullRequestLink).toBeNull();
      const url = new URL(result.pullRequestUrl!);
      expect(url.origin + url.pathname).toBe(`${webUrl.replace(/\/$/, '')}/new/intake/2026-q4`);
      expect([...url.searchParams.keys()]).toEqual(['filename', 'value']);
      expect(url.searchParams.get('filename')).toBe('onboarding/retail/returns-helper.json');
      expect(url.hash).toBe('');
    }
  });

  it('keeps a text that looks like a query string inside the one value', () => {
    const result = build({ ...DRAFT, businessPurpose: 'a&filename=evil.json#frag?x=1' });
    const url = new URL(result.pullRequestUrl!);
    expect(url.hash).toBe('');
    expect(url.searchParams.getAll('filename')).toEqual(['onboarding/retail/returns-helper.json']);
    expect(JSON.parse(url.searchParams.get('value')!).businessPurpose).toBe('a&filename=evil.json#frag?x=1');
  });

  it('encodes each segment of a branch name and keeps its slashes', () => {
    expect(pullRequestUrl({ ...REPO, branch: 'intake/2026 q4' }, 'a.json', '{}')).toBe(
      'https://github.example.com/example-org/agent-onboarding/new/intake/2026%20q4?filename=a.json&value=%7B%7D',
    );
    expect(pullRequestUrl({ ...REPO, webUrl: `${REPO.webUrl}/` }, 'a.json', '{}')).toContain('/agent-onboarding/new/main?');
  });

  it('falls back to the download above the length limit, and offers the link just below it', () => {
    const long = build({ ...DRAFT, businessPurpose: 'p'.repeat(2000) + ' ' });
    // 2000 characters of purpose alone fit.
    expect(long.pullRequestUrl).not.toBeNull();
    expect(long.pullRequestUrl!.length).toBeLessThanOrEqual(MAX_PULL_REQUEST_URL_LENGTH);
    // The same length in characters that take nine bytes each in an address does not.
    const tooLong = build({ ...DRAFT, businessPurpose: '€'.repeat(2000) });
    expect(tooLong.pullRequestUrl).toBeNull();
    expect(tooLong.pullRequestLink).toBe('too_long');
    expect(PULL_REQUEST_LINK_NOTE.too_long).toContain('Download it');
    // The descriptor itself is whole either way.
    expect(JSON.parse(tooLong.descriptorJson).businessPurpose).toHaveLength(2000);
    expect(MAX_PULL_REQUEST_URL_LENGTH).toBe(6000);
  });
});

describe('copies of other contracts', () => {
  const initSrc = readFileSync(new URL('../../../../../packages/developer-cli/src/init.ts', import.meta.url), 'utf8');

  it('uses the identifier patterns of agenticai init', () => {
    expect(initSrc).toContain(`const TENANT_REGEX = /${ONBOARDING_PATTERNS.tenantId}/;`);
    expect(initSrc).toContain(`const AGENT_REGEX = /${ONBOARDING_PATTERNS.agentId}/;`);
    expect(initSrc).toContain(`!/${ONBOARDING_PATTERNS.workstreamId}/.test(opts.workstreamId)`);
  });

  it('offers exactly the kinds agenticai init scaffolds', () => {
    const union = /export type ScaffoldKind =([^;]+);/.exec(initSrc)![1];
    expect([...union.matchAll(/"([^"]+)"/g)].map((m) => m[1])).toEqual([...SCAFFOLD_KINDS]);
  });

  it('uses the classes and lengths of the registration schema, so an intake can become a registration', () => {
    expect([...ONBOARDING_RISK_CLASSES]).toEqual([...RISK_CLASSES]);
    expect([...ONBOARDING_DATA_CLASSIFICATIONS]).toEqual([...DATA_CLASSIFICATIONS]);
    expect(ONBOARDING_LENGTHS.ownerGroup).toBe(LENGTHS.ownerGroup.max);
    expect(ONBOARDING_LENGTHS.costCentre).toBe(LENGTHS.costCentre.max);
    expect(ONBOARDING_LENGTHS.businessPurpose).toBe(LENGTHS.businessPurpose.max);
    expect(ONBOARDING_LENGTHS.goldenPathName).toBe(LENGTHS.goldenPathName.max);
    expect(ONBOARDING_LENGTHS.goldenPathVersion).toBe(LENGTHS.goldenPathVersion.max);
    // Every identifier the intake accepts is one the registration accepts.
    for (const id of ['a', 'retail', `a${'-'.repeat(30)}`]) {
      expect(new RegExp(ONBOARDING_PATTERNS.agentId).test(id)).toBe(true);
      expect(new RegExp(PATTERNS.agentId).test(id)).toBe(true);
    }
  });

  // The catalog's own rules for a name and a version, in the schema of the API package. They are
  // checked when the file is there.
  const catalogSchemaUrl = new URL('../../../api/schemas/golden-paths-1.0.json', import.meta.url);
  it.skipIf(!existsSync(catalogSchemaUrl))('uses the name and version patterns of the golden-path catalog', () => {
    const path = JSON.parse(readFileSync(catalogSchemaUrl, 'utf8')).properties.paths.items.properties;
    expect(path.name.pattern).toBe(ONBOARDING_PATTERNS.goldenPathName);
    expect(path.versions.items.properties.version.pattern).toBe(ONBOARDING_PATTERNS.goldenPathVersion);
    expect(path.kind.enum).toEqual([...SCAFFOLD_KINDS]);
  });

  // The descriptor schema belongs to the API package. It is checked when it is there; until
  // then the field list above is the contract.
  const schemaUrl = new URL('../../../api/schemas/agent-onboarding-1.0.json', import.meta.url);
  it.skipIf(!existsSync(schemaUrl))('builds a descriptor the descriptor schema of the API package accepts', () => {
    type Prop = { const?: string; enum?: string[]; pattern?: string; minLength?: number; maxLength?: number; type?: string; required?: string[]; properties?: Record<string, Prop>; additionalProperties?: boolean };
    const schema = JSON.parse(readFileSync(schemaUrl, 'utf8')) as Prop;
    const check = (value: unknown, prop: Prop, where: string) => {
      if (prop.properties) {
        const object = value as Record<string, unknown>;
        for (const key of prop.required ?? []) expect(object, `${where}.${key} is required`).toHaveProperty(key);
        if (prop.additionalProperties === false) {
          for (const key of Object.keys(object)) expect(Object.keys(prop.properties), `${where}.${key} is not in the schema`).toContain(key);
        }
        for (const [key, child] of Object.entries(prop.properties)) if (key in object) check(object[key], child, `${where}.${key}`);
        return;
      }
      if (prop.const !== undefined) expect(value, where).toBe(prop.const);
      if (prop.enum) expect(prop.enum, where).toContain(value);
      if (prop.pattern) expect(new RegExp(prop.pattern).test(String(value)), `${where} matches ${prop.pattern}`).toBe(true);
      if (prop.minLength !== undefined) expect(String(value).length, where).toBeGreaterThanOrEqual(prop.minLength);
      if (prop.maxLength !== undefined) expect(String(value).length, where).toBeLessThanOrEqual(prop.maxLength);
    };
    check(build().descriptor, schema, 'descriptor');
    check(build({ ...DRAFT, workstreamId: 'retail-ws', goldenPathName: 'agenticai-multi-agent' }).descriptor, schema, 'descriptor');
    // Typed by hand against an API without the catalog, with no label for the caller, at the length limits.
    const byHand = { ...DRAFT, goldenPathName: 'In.House_2', goldenPathVersion: '1.0.0-rc.1+build.5', kind: 'crewai', businessPurpose: 'p'.repeat(2000) };
    expect(validateOnboarding(byHand, null)).toEqual({});
    check(buildOnboarding(byHand, null, null, { requestedBy: '', now: NOW }).descriptor, schema, 'descriptor');
    expect(schema.properties?.schema?.const).toBe(ONBOARDING_SCHEMA);
    // Every field the descriptor carries is one the schema requires, and the other way round.
    expect([...(schema.required ?? [])].sort()).toEqual(Object.keys(build().descriptor).sort());
    // The same classes, kinds and identifier patterns as the form validates.
    expect(schema.properties?.kind?.enum).toEqual([...SCAFFOLD_KINDS]);
    expect(schema.properties?.riskClass?.enum).toEqual([...ONBOARDING_RISK_CLASSES]);
    expect(schema.properties?.dataClassification?.enum).toEqual([...ONBOARDING_DATA_CLASSIFICATIONS]);
    expect(schema.properties?.tenantId?.pattern).toBe(ONBOARDING_PATTERNS.tenantId);
    expect(schema.properties?.agentId?.pattern).toBe(ONBOARDING_PATTERNS.agentId);
    expect(schema.properties?.workstreamId?.pattern).toBe(ONBOARDING_PATTERNS.workstreamId);
    expect(schema.properties?.requestedBy?.maxLength).toBe(ONBOARDING_LENGTHS.requestedBy);
  });
});

describe('the intake page', () => {
  it('makes no request of its own beyond reading the catalog, and writes nowhere', () => {
    expect(intakeSrc).not.toMatch(/fetch\(|axios|client\./);
    expect([...pageSrc.matchAll(/(\w+Api)\.(\w+)\(/g)].map((m) => `${m[1]}.${m[2]}`)).toEqual(['catalogApi.goldenPaths']);
    expect(pageSrc).not.toMatch(/\.(post|put|patch|delete)\s*[<(]/);
  });

  it('says what happens and what does not, above the form and with the result', () => {
    expect(NOTHING_CREATED_NOTE).toContain('Nothing is created in any account');
    expect(NOTHING_CREATED_NOTE).toContain('You open the pull request yourself');
    expect(pageSrc.match(/\{NOTHING_CREATED_NOTE\}/g)).toHaveLength(2);
  });

  it('opens the repository in a new tab without handing it the page, and only when there is a link', () => {
    expect(pageSrc).toContain('{result.pullRequestUrl && (');
    expect(pageSrc).toContain('<a href={result.pullRequestUrl} target="_blank" rel="noopener noreferrer"');
  });

  it('offers "Start the registration" only with governed actions on, carrying the answers in the router state', () => {
    expect(pageSrc).toContain('{governedActions && (\n          <Link to="/registrations/new" state={{ [ONBOARDING_STATE_KEY]: result.registrationPrefill }}');
    expect(ONBOARDING_STATE_KEY).toBe('onboarding');
  });

  it('falls back to free text when the API does not serve the catalog', () => {
    expect(pageSrc).toContain('isNotFound(catalogRead.cause)');
    expect(pageSrc).toContain('so enter the golden path and its version by hand');
  });
});
