// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { describe, expect, it, vi } from 'vitest';
import configSrc from './runtimeConfig.ts?raw';
import {
  CONFIG_PATHS,
  DEFAULT_ONBOARDING_BRANCH,
  DEFAULT_ONBOARDING_PATH_TEMPLATE,
  getRuntimeConfig,
  isUnusableValue,
  loadRuntimeConfig,
  parseOnboardingRepository,
  parseRuntimeConfig,
  setRuntimeConfig,
} from './runtimeConfig';

const COGNITO = {
  authority: 'https://cognito-idp.eu-west-1.amazonaws.com/eu-west-1_EXAMPLE',
  clientId: 'exampleclientid',
  domain: 'https://example-portal.auth.eu-west-1.amazoncognito.com',
  scopes: ['openid', 'email', 'profile'],
};
const ENTRA = {
  tenantId: '1a2b3c4d-1111-4222-8333-a1b2c3d4e5f6',
  clientId: '9f8e7d6c-4444-4555-8666-f6e5d4c3b2a1',
  apiScope: 'api://example-api/access_as_user',
};
const VALID = {
  apiBaseUrl: '/api/v1',
  authProvider: 'cognito',
  cognito: COGNITO,
  environment: 'nonprod',
  features: { readOnly: true },
};

/** An all-zero example GUID, built at run time so no account-shaped literal is in the source. */
const zeroGuid = (last: string) => `00000000-0000-0000-0000-${last.padStart(12, '0')}`;

function ok(raw: unknown) {
  const result = parseRuntimeConfig(raw);
  if ('errors' in result) throw new Error(`expected a config, got: ${result.errors.join(' | ')}`);
  return result.config;
}
function errors(raw: unknown): string[] {
  const result = parseRuntimeConfig(raw);
  return 'errors' in result ? result.errors : [];
}

describe('parseRuntimeConfig', () => {
  it('accepts a Cognito configuration and carries every field', () => {
    expect(ok(VALID)).toEqual({
      apiBaseUrl: '/api/v1',
      authProvider: 'cognito',
      cognito: COGNITO,
      environment: 'nonprod',
      features: { readOnly: true, governedActions: false },
    });
  });

  it('accepts an Entra configuration with an absolute API URL', () => {
    const config = ok({ apiBaseUrl: 'https://api.example.com/api/v1/', authProvider: 'entra', entra: ENTRA, environment: 'prod' });
    expect(config.authProvider).toBe('entra');
    expect(config.entra).toEqual(ENTRA);
    expect(config.cognito).toBeUndefined();
    expect(config.environment).toBe('prod');
    expect(config.apiBaseUrl).toBe('https://api.example.com/api/v1');
  });

  it('ignores the block of the provider that is not selected', () => {
    const config = ok({ ...VALID, entra: { tenantId: '<tenantId>', clientId: '', apiScope: '' } });
    expect(config.entra).toBeUndefined();
  });

  it('defaults environment to nonprod, scopes to the OIDC basics and readOnly to true', () => {
    const { scopes: _scopes, ...cognitoWithoutScopes } = COGNITO;
    void _scopes;
    const config = ok({ apiBaseUrl: '/api/v1', authProvider: 'cognito', cognito: cognitoWithoutScopes });
    expect(config.environment).toBe('nonprod');
    expect(config.cognito?.scopes).toEqual(['openid', 'email', 'profile']);
    expect(config.features.readOnly).toBe(true);
  });

  it('turns readOnly off only for an explicit false', () => {
    expect(ok({ ...VALID, features: { readOnly: false } }).features.readOnly).toBe(false);
    expect(ok({ ...VALID, features: { readOnly: 'no' } }).features.readOnly).toBe(true);
    expect(ok({ ...VALID, features: undefined }).features.readOnly).toBe(true);
  });

  it('turns governed actions on only for the boolean true', () => {
    expect(ok(VALID).features.governedActions).toBe(false);
    for (const value of ['true', 1, 'yes', null, {}]) {
      expect(ok({ ...VALID, features: { governedActions: value } }).features.governedActions).toBe(false);
    }
    expect(ok({ ...VALID, features: { governedActions: true } }).features.governedActions).toBe(true);
  });

  it('carries the cost flag only for the boolean true, and no such key otherwise', () => {
    // The portal stack writes `cost: true` when the deployment collects cost, and no key when it does not.
    expect(ok({ ...VALID, features: { readOnly: true, cost: true } }).features).toEqual({ readOnly: true, governedActions: false, cost: true });
    expect(ok({ ...VALID, features: { governedActions: true, cost: true } }).features).toEqual({ readOnly: true, governedActions: true, cost: true });
    for (const value of [false, 'true', 1, 'yes', null, {}, undefined]) {
      const features = ok({ ...VALID, features: { readOnly: true, cost: value } }).features;
      expect(features.cost).toBeUndefined();
      expect(Object.keys(features).sort()).toEqual(['governedActions', 'readOnly']);
    }
    expect('cost' in ok(VALID).features).toBe(false);
    // It switches nothing else on.
    expect(ok({ ...VALID, features: { cost: true } }).features.governedActions).toBe(false);
  });

  it('carries the two governed decisions with a switch of their own only for the boolean true, and only with governed actions', () => {
    // The portal stack writes each key as true while its opt-in is on, and no key otherwise.
    const on = { governedActions: true, releaseApproval: true, changeProposals: true };
    expect(ok({ ...VALID, features: on }).features).toEqual({ readOnly: true, governedActions: true, releaseApproval: true, changeProposals: true });
    expect(ok({ ...VALID, features: { governedActions: true, releaseApproval: true } }).features).toEqual({ readOnly: true, governedActions: true, releaseApproval: true });
    expect(ok({ ...VALID, features: { governedActions: true, changeProposals: true } }).features).toEqual({ readOnly: true, governedActions: true, changeProposals: true });
    for (const value of [false, 'true', 1, 'yes', null, {}, undefined]) {
      const features = ok({ ...VALID, features: { governedActions: true, releaseApproval: value, changeProposals: value } }).features;
      expect(Object.keys(features).sort()).toEqual(['governedActions', 'readOnly']);
    }
    // Neither is carried without governed actions: a file that says so is read as off, not as an error.
    for (const governedActions of [false, undefined, 'true']) {
      const features = ok({ ...VALID, features: { governedActions, releaseApproval: true, changeProposals: true } }).features;
      expect(features.releaseApproval).toBeUndefined();
      expect(features.changeProposals).toBeUndefined();
    }
    expect('releaseApproval' in ok(VALID).features).toBe(false);
    expect('changeProposals' in ok(VALID).features).toBe(false);
    // Neither switches governed actions on.
    expect(ok({ ...VALID, features: { releaseApproval: true, changeProposals: true } }).features.governedActions).toBe(false);
  });

  it('carries that people sign in at their organization’s identity source only for the boolean true beside the user pool, and no such key otherwise', () => {
    // The portal stack writes `federatedSignIn: true` at the top of the file when sign-in is the
    // user pool with the SAML option on, and no key in every other case.
    expect(ok({ ...VALID, federatedSignIn: true })).toEqual({
      apiBaseUrl: '/api/v1',
      authProvider: 'cognito',
      cognito: COGNITO,
      federatedSignIn: true,
      environment: 'nonprod',
      features: { readOnly: true, governedActions: false },
    });
    // Twins: a file without the key (a user pool with local users), and every value that is not the boolean `true`.
    expect('federatedSignIn' in ok(VALID)).toBe(false);
    for (const value of [false, 'true', 1, 'yes', null, {}, undefined]) {
      expect('federatedSignIn' in ok({ ...VALID, federatedSignIn: value })).toBe(false);
    }
    // It qualifies the user pool only: Microsoft Entra ID sign-in is not reworded by it.
    const entra = ok({ apiBaseUrl: '/api/v1', authProvider: 'entra', entra: ENTRA, federatedSignIn: true });
    expect('federatedSignIn' in entra).toBe(false);
    // The key is read at the top of the file, where the stack writes it, not among the features.
    expect('federatedSignIn' in ok({ ...VALID, features: { readOnly: true, federatedSignIn: true } })).toBe(false);
    expect(ok({ ...VALID, federatedSignIn: true }).features).toEqual({ readOnly: true, governedActions: false });
    // It is never an error of the file, and it changes nothing else of what is read.
    expect(errors({ ...VALID, federatedSignIn: 'workforce' })).toEqual([]);
    const { federatedSignIn: _flag, ...rest } = ok({ ...VALID, federatedSignIn: true });
    void _flag;
    expect(rest).toEqual(ok(VALID));
  });

  it('rejects a non-object', () => {
    expect(errors(null)).toHaveLength(1);
    expect(errors([])).toHaveLength(1);
    expect(errors('text')).toHaveLength(1);
  });

  it('names an unknown or missing authProvider', () => {
    expect(errors({ ...VALID, authProvider: 'saml' })).toContain('authProvider: must be "cognito" or "entra".');
    expect(errors({ apiBaseUrl: '/api/v1' })).toContain('authProvider: must be "cognito" or "entra".');
  });

  it('requires the block of the selected provider', () => {
    expect(errors({ ...VALID, cognito: undefined })).toContain('cognito: required when authProvider is "cognito".');
    expect(errors({ apiBaseUrl: '/api/v1', authProvider: 'entra' })).toContain('entra: required when authProvider is "entra".');
  });

  it('reports every placeholder field by name', () => {
    const found = errors({
      ...VALID,
      cognito: { authority: 'https://cognito-idp.<region>.amazonaws.com/<userPoolId>', clientId: '', domain: undefined },
    });
    expect(found).toEqual([
      'cognito.authority: missing or still a placeholder.',
      'cognito.clientId: missing or still a placeholder.',
      'cognito.domain: missing or still a placeholder.',
    ]);
  });

  it('rejects an all-zero GUID as an Entra tenant or client id', () => {
    const found = errors({
      apiBaseUrl: '/api/v1',
      authProvider: 'entra',
      entra: { ...ENTRA, tenantId: zeroGuid('1') },
    });
    expect(found).toEqual(['entra.tenantId: missing or still a placeholder.']);
  });

  it('requires https for the Cognito authority and domain', () => {
    const found = errors({ ...VALID, cognito: { ...COGNITO, domain: 'http://example-portal.auth.example.com' } });
    expect(found).toEqual(['cognito.domain: must be an https URL.']);
  });

  it('requires the openid scope and a well-formed scope list', () => {
    expect(errors({ ...VALID, cognito: { ...COGNITO, scopes: ['email'] } })).toEqual(['cognito.scopes: must include "openid".']);
    expect(errors({ ...VALID, cognito: { ...COGNITO, scopes: 'openid' } })).toContain(
      'cognito.scopes: must be an array of non-empty strings.',
    );
  });

  it('accepts a same-origin path, https, and loopback http for the API, and nothing else', () => {
    expect(ok({ ...VALID, apiBaseUrl: 'http://localhost:8000/api/v1' }).apiBaseUrl).toBe('http://localhost:8000/api/v1');
    for (const bad of ['http://api.example.com/api/v1', '//evil.example.com/api', 'api/v1', 'javascript:alert(1)']) {
      expect(errors({ ...VALID, apiBaseUrl: bad })).toEqual([
        'apiBaseUrl: must be an https URL or a same-origin path such as "/api/v1".',
      ]);
    }
    expect(errors({ ...VALID, apiBaseUrl: '' })).toEqual(['apiBaseUrl: missing or still a placeholder.']);
  });

  it('rejects an unknown environment', () => {
    expect(errors({ ...VALID, environment: 'staging' })).toEqual(['environment: must be "nonprod" or "prod".']);
  });

  it('never throws, whatever it is given', () => {
    for (const raw of [undefined, 0, { cognito: 1 }, { authProvider: {}, apiBaseUrl: {} }, { ...VALID, cognito: [] }]) {
      expect(() => parseRuntimeConfig(raw)).not.toThrow();
    }
  });
});

// The portal stack's own source, when it is in the tree beside the front end: it writes the file this module reads.
const stackSources = import.meta.glob('../../../../platform-account/lib/agent-factory-portal-stack.ts', { query: '?raw', import: 'default', eager: true }) as Record<string, string>;
const stackSrc = Object.values(stackSources)[0] ?? '';

describe('the key for workforce sign-in, as the portal stack writes it', () => {
  it('is read in one line, in the form the feature flags are read in', () => {
    // Anything but the boolean `true` is off. The blueprint's conformance suite reads the lines of
    // this form for the feature flags; this one keeps the same form, so it can be read the same way.
    expect(configSrc).toContain('const federatedSignIn = raw.federatedSignIn === true;');
    expect(configSrc).toContain("...(provider === 'cognito' && federatedSignIn ? { federatedSignIn: true } : {}),");
  });

  it.skipIf(stackSrc === '')('has the name the stack exports for it', () => {
    const key = /^export const PORTAL_FEDERATED_SIGN_IN_KEY = "([A-Za-z]+)";$/m.exec(stackSrc)?.[1];
    expect(key).toBe('federatedSignIn');
    expect(ok({ ...VALID, [String(key)]: true }).federatedSignIn).toBe(true);
  });
});

describe('the onboarding repository', () => {
  const REPO = {
    provider: 'github',
    webUrl: 'https://github.example.com/example-org/agent-onboarding',
    branch: 'main',
    pathTemplate: 'onboarding/{tenantId}/{agentId}.json',
  };
  const problems = (block: unknown) => parseOnboardingRepository(block).problems;

  it('is absent, with nothing said, when the file names none', () => {
    const config = ok(VALID);
    expect(config.onboardingRepository).toBeUndefined();
    expect(config.onboardingRepositoryProblems).toBeUndefined();
    expect(ok({ ...VALID, onboardingRepository: null }).onboardingRepository).toBeUndefined();
    expect(parseOnboardingRepository(undefined)).toEqual({ problems: [] });
  });

  it('carries a complete block as it is', () => {
    const config = ok({ ...VALID, onboardingRepository: REPO });
    expect(config.onboardingRepository).toEqual(REPO);
    expect(config.onboardingRepositoryProblems).toBeUndefined();
  });

  it('defaults the branch and the path, and drops a trailing slash of the address', () => {
    expect(ok({ ...VALID, onboardingRepository: { provider: 'github', webUrl: `${REPO.webUrl}/` } }).onboardingRepository).toEqual({
      provider: 'github',
      webUrl: REPO.webUrl,
      branch: DEFAULT_ONBOARDING_BRANCH,
      pathTemplate: DEFAULT_ONBOARDING_PATH_TEMPLATE,
    });
    expect(DEFAULT_ONBOARDING_BRANCH).toBe('main');
    expect(DEFAULT_ONBOARDING_PATH_TEMPLATE).toBe('onboarding/{tenantId}/{agentId}.json');
    expect(parseOnboardingRepository({ ...REPO, branch: null, pathTemplate: null }).repository?.branch).toBe('main');
  });

  it('accepts a branch with slashes and a path without a tenant', () => {
    const repository = parseOnboardingRepository({ ...REPO, branch: 'intake/2026-q4', pathTemplate: 'requests/{agentId}.onboarding.json' }).repository;
    expect(repository?.branch).toBe('intake/2026-q4');
    expect(repository?.pathTemplate).toBe('requests/{agentId}.onboarding.json');
  });

  it('never stops the portal for a block that cannot be used: the portal starts without a repository and keeps the reason', () => {
    const config = ok({ ...VALID, onboardingRepository: { ...REPO, webUrl: 'http://github.example.com/example-org/agent-onboarding' } });
    expect(config.onboardingRepository).toBeUndefined();
    expect(config.onboardingRepositoryProblems).toEqual([
      'onboardingRepository.webUrl: must be an https URL without credentials, query or fragment.',
    ]);
    // Everything else of the file is as it was.
    expect(config.apiBaseUrl).toBe('/api/v1');
    expect(errors({ ...VALID, onboardingRepository: 'https://github.example.com/example-org/agent-onboarding' })).toEqual([]);
  });

  it('accepts only an https address of a repository page, with no credentials, query or fragment', () => {
    const address = 'onboardingRepository.webUrl: must be an https URL without credentials, query or fragment.';
    const page = 'onboardingRepository.webUrl: must be the address of the repository page, as https://<host>/<owner>/<repository>.';
    for (const webUrl of [
      'http://github.example.com/example-org/agent-onboarding',
      'javascript:alert(1)',
      'github.example.com/example-org/agent-onboarding',
      'https://user:secret@github.example.com/example-org/agent-onboarding',
      'https://github.example.com/example-org/agent-onboarding?tab=readme',
      'https://github.example.com/example-org/agent-onboarding#readme',
      'http://localhost:3000/example-org/agent-onboarding',
    ]) {
      expect(problems({ ...REPO, webUrl })).toEqual([address]);
    }
    for (const webUrl of [
      'https://github.example.com',
      'https://github.example.com/example-org',
      'https://github.example.com/example-org/agent-onboarding/tree/main',
      'https://github.example.com/example-org/agent-onboarding.git',
    ]) {
      expect(problems({ ...REPO, webUrl })).toEqual([page]);
    }
    expect(problems({ ...REPO, webUrl: 'https://<host>/<owner>/<repository>' })).toEqual(['onboardingRepository.webUrl: missing or still a placeholder.']);
    expect(problems({ ...REPO, webUrl: undefined })).toEqual(['onboardingRepository.webUrl: missing or still a placeholder.']);
  });

  it('refuses an address that a URL parser accepts and that is not the repository page as text', () => {
    const address = 'onboardingRepository.webUrl: must be an https URL without credentials, query or fragment.';
    const page = 'onboardingRepository.webUrl: must be the address of the repository page, as https://<host>/<owner>/<repository>.';
    // A "?" or "#" with nothing after it: the parser reports no query and no fragment for these.
    for (const webUrl of [`${REPO.webUrl}?`, `${REPO.webUrl}#`, `${REPO.webUrl}/?`, `${REPO.webUrl}?#`]) {
      expect(new URL(webUrl).search + new URL(webUrl).hash).toBe('');
      expect(parseOnboardingRepository({ ...REPO, webUrl })).toEqual({ problems: [address] });
    }
    // Two path segments for the parser, and not an owner and a repository written out.
    for (const webUrl of [
      'https://github.example.com/example-org/agent-onboarding%2f..%2f..',
      'https://github.example.com/example-org/agent%20onboarding',
      'https://github.example.com\\example-org\\agent-onboarding',
      'https://github.example.com/x/../example-org/agent-onboarding',
      'https://github.example.com/example-org/./agent-onboarding',
      'HTTPS://github.example.com/example-org/agent-onboarding',
      'https://github.example.com/example-org/agent-onboarding;x=1',
      'https://github.example.com/example-org/agent-onboarding&x=1',
      'https://github.example.com/exämple-org/agent-onboarding',
    ]) {
      expect(parseOnboardingRepository({ ...REPO, webUrl })).toEqual({ problems: [page] });
    }
    // The twins: an address that is exactly a host, an owner and a repository is kept as written.
    for (const webUrl of [
      REPO.webUrl,
      'https://github.example.com:8443/example-org/agent-onboarding',
      'https://git.internal.example.com/Example_Org/agent.onboarding-2',
      'https://xn--bcher-kva.example/o/r',
    ]) {
      expect(parseOnboardingRepository({ ...REPO, webUrl })).toEqual({ repository: { ...REPO, webUrl }, problems: [] });
    }
    // A trailing slash is still dropped, and the rest must then be the page.
    expect(parseOnboardingRepository({ ...REPO, webUrl: `${REPO.webUrl}//` }).repository?.webUrl).toBe(REPO.webUrl);
  });

  it('knows one provider', () => {
    expect(problems({ ...REPO, provider: 'gitlab' })).toEqual(['onboardingRepository.provider: must be "github".']);
    expect(problems({ ...REPO, provider: undefined })).toEqual(['onboardingRepository.provider: must be "github".']);
  });

  it('refuses a branch or a path that could leave its place in the address', () => {
    const branch = 'onboardingRepository.branch: must be a branch name of letters, digits, ".", "_", "-" and "/".';
    for (const value of ['', 'main?x=1', 'a b', '../main', 'a/../b', 'a//b', 'main/', '-main', 7]) {
      expect(problems({ ...REPO, branch: value })).toEqual([branch]);
    }
    const path = problems({ ...REPO, pathTemplate: 'onboarding/{agent}.json' });
    expect(path).toHaveLength(1);
    expect(path[0]).toContain('must be a relative path that contains {agentId}');
    for (const value of [
      '',
      '/onboarding/{agentId}.json',
      'onboarding/../{agentId}.json',
      'onboarding/{tenantId}.json',
      'onboarding/{agentId}?x.json',
      'onboarding/{agentId',
      'onboarding/<tenantId>/<agentId>.json',
      'onboarding//{agentId}.json',
      9,
    ]) {
      expect(problems({ ...REPO, pathTemplate: value })).toHaveLength(1);
    }
  });

  it('names every problem of a block, and gives no repository then', () => {
    const result = parseOnboardingRepository({ provider: 'bitbucket', webUrl: '', branch: '..', pathTemplate: 'x' });
    expect(result.repository).toBeUndefined();
    expect(result.problems).toHaveLength(4);
    expect(parseOnboardingRepository([])).toEqual({ problems: ['onboardingRepository: must be an object, or absent.'] });
    expect(parseOnboardingRepository('x')).toEqual({ problems: ['onboardingRepository: must be an object, or absent.'] });
  });
});

describe('isUnusableValue', () => {
  it('treats empty, placeholder, zero-GUID and non-string values as unusable', () => {
    for (const v of ['', '   ', '<clientId>', 'x>y', zeroGuid('2'), undefined, null, 7]) {
      expect(isUnusableValue(v)).toBe(true);
    }
    expect(isUnusableValue('exampleclientid')).toBe(false);
  });
});

function response(body: string, status = 200) {
  return { ok: status >= 200 && status < 300, status, text: async () => body };
}

describe('loadRuntimeConfig', () => {
  it('reads /config.json first and does not touch the local fallback when it is valid', async () => {
    const fetchImpl = vi.fn(async () => response(JSON.stringify(VALID)));
    const result = await loadRuntimeConfig(fetchImpl);
    expect(result).toMatchObject({ ok: true, source: '/config.json' });
    expect(fetchImpl).toHaveBeenCalledTimes(1);
    expect(fetchImpl).toHaveBeenCalledWith('/config.json', { cache: 'no-store' });
  });

  it('falls back to /config.local.json when /config.json is missing', async () => {
    const fetchImpl = vi.fn(async (path: string) =>
      path === '/config.json' ? response('not found', 404) : response(JSON.stringify(VALID)),
    );
    const result = await loadRuntimeConfig(fetchImpl);
    expect(result).toMatchObject({ ok: true, source: '/config.local.json' });
    expect(fetchImpl.mock.calls.map((c) => c[0])).toEqual([...CONFIG_PATHS]);
  });

  it('treats an HTML answer with status 200 (a single-page fallback) as a missing file', async () => {
    const fetchImpl = vi.fn(async (path: string) =>
      path === '/config.json' ? response('<!doctype html><html></html>') : response(JSON.stringify(VALID)),
    );
    expect(await loadRuntimeConfig(fetchImpl)).toMatchObject({ ok: true, source: '/config.local.json' });
  });

  it('reports both paths when neither file exists', async () => {
    const result = await loadRuntimeConfig(async () => response('', 404));
    expect(result).toEqual({
      ok: false,
      errors: ['/config.json: not found (HTTP 404).', '/config.local.json: not found (HTTP 404).'],
    });
  });

  it('does not hide an invalid /config.json behind a valid local file', async () => {
    const fetchImpl = vi.fn(async (path: string) =>
      path === '/config.json' ? response(JSON.stringify({ ...VALID, authProvider: 'saml' })) : response(JSON.stringify(VALID)),
    );
    const result = await loadRuntimeConfig(fetchImpl);
    expect(result).toEqual({ ok: false, errors: ['/config.json · authProvider: must be "cognito" or "entra".'] });
    expect(fetchImpl).toHaveBeenCalledTimes(1);
  });

  it('survives a fetch that rejects', async () => {
    const result = await loadRuntimeConfig(async () => {
      throw new Error('network down');
    });
    expect(result).toEqual({
      ok: false,
      errors: ['/config.json: could not be fetched.', '/config.local.json: could not be fetched.'],
    });
  });
});

describe('the active configuration', () => {
  it('is null until the entry point sets it', () => {
    expect(getRuntimeConfig()).toBeNull();
    const config = ok(VALID);
    setRuntimeConfig(config);
    expect(getRuntimeConfig()).toBe(config);
  });
});
