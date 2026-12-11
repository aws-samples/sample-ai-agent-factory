// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0

/**
 * Runtime configuration for the Agent Factory Portal.
 *
 * The deployed site serves `/config.json`, written by infrastructure next to the bundle, so one
 * build can be promoted across environments. Nothing here is read at build time and nothing
 * throws at module load: a missing or invalid file becomes a result the entry point renders as
 * a configuration error page.
 */

export type AuthProviderName = 'cognito' | 'entra';
export type PortalEnvironment = 'nonprod' | 'prod';

export interface CognitoConfig {
  /** `https://cognito-idp.<region>.amazonaws.com/<userPoolId>` (the OIDC issuer). */
  authority: string;
  /** App client id. The API's JWT authorizer checks it as the token audience. */
  clientId: string;
  /** Hosted UI domain, `https://<prefix>.auth.<region>.amazoncognito.com`. */
  domain: string;
  scopes: string[];
}

export interface EntraConfig {
  tenantId: string;
  clientId: string;
  /** `api://<application id>/<scope name>`. */
  apiScope: string;
}

/**
 * The repository that receives onboarding descriptors. The portal holds no credential for it:
 * the values only build a link to the host's own new-file page, which the person opens signed
 * in as themselves.
 */
export interface OnboardingRepository {
  provider: 'github';
  /** `https://<host>/<owner>/<repository>`, no trailing slash, no query. */
  webUrl: string;
  /** The branch the new-file page starts from. `main` when the file names none. */
  branch: string;
  /**
   * Path of a descriptor in the repository. `{agentId}` must be in it and `{tenantId}` may be;
   * no other placeholder is known. `onboarding/{tenantId}/{agentId}.json` when the file names none.
   */
  pathTemplate: string;
}

export const DEFAULT_ONBOARDING_BRANCH = 'main';
export const DEFAULT_ONBOARDING_PATH_TEMPLATE = 'onboarding/{tenantId}/{agentId}.json';

export interface RuntimeConfig {
  /** Absolute `https://…/api/v1`, or a same-origin path such as `/api/v1`. No trailing slash. */
  apiBaseUrl: string;
  authProvider: AuthProviderName;
  cognito?: CognitoConfig;
  entra?: EntraConfig;
  /**
   * People sign in at their organization's own identity source, and the user pool only passes
   * them on (workforce sign-in over SAML): nobody signs in at a page of the user pool itself.
   * Present, and `true`, only when the file says the boolean `true` beside
   * `authProvider: "cognito"`, which the portal stack writes with the SAML option on. It
   * decides how the sign-in page is worded and nothing else: the sign-in is the same redirect
   * with it and without it.
   */
  federatedSignIn?: boolean;
  environment: PortalEnvironment;
  features: {
    readOnly: boolean;
    /** Governed registration and approval screens. Off unless explicitly `true`. */
    governedActions: boolean;
    /**
     * The deployment collects billed cost. Present, and `true`, only when the file says the
     * boolean `true`. It only decides whether the menu offers the Cost page to the roles the
     * API answers it to: what there is to show is always the API's word.
     */
    cost?: boolean;
    /**
     * A function of the deployment takes a person's decision on a pipeline's production
     * approval. Present, and `true`, only when the file says the boolean `true`. Without it no
     * route takes such a decision, so the Release evidence view offers none.
     */
    releaseApproval?: boolean;
    /**
     * The deployment takes change proposals (a policy mode, tool subscriptions). Present, and
     * `true`, only when the file says the boolean `true`. Without it the portal has no
     * Proposals page and offers no proposal anywhere.
     */
    changeProposals?: boolean;
  };
  /** Absent unless the deployment names a usable repository for onboarding descriptors. */
  onboardingRepository?: OnboardingRepository;
  /**
   * Why the repository block of the file cannot be used. Absent when the file has no such
   * block or the block is usable. The portal still starts: only the pre-filled link is not
   * offered, and the onboarding page says why.
   */
  onboardingRepositoryProblems?: string[];
}

export type ConfigResult =
  | { ok: true; config: RuntimeConfig; source: string }
  | { ok: false; errors: string[] };

/** Fetched in order. The second is a local-development fallback and is never part of a build. */
export const CONFIG_PATHS = ['/config.json', '/config.local.json'] as const;

const DEFAULT_COGNITO_SCOPES = ['openid', 'email', 'profile'];

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

/**
 * True when a value cannot be used: empty, an unfilled `<placeholder>`, or an all-zero GUID.
 * An example value copied into a deployed file is as broken as a missing one, and is reported
 * the same way.
 */
export function isUnusableValue(raw: unknown): boolean {
  if (typeof raw !== 'string') return true;
  const value = raw.trim();
  if (value === '') return true;
  if (value.includes('<') || value.includes('>')) return true;
  return value.startsWith('00000000-0000-0000-0000-');
}

function isHttpsUrl(value: string): boolean {
  try {
    const url = new URL(value);
    if (url.protocol === 'https:') return true;
    // Plain HTTP is accepted for a loopback back end only.
    return url.protocol === 'http:' && (url.hostname === 'localhost' || url.hostname === '127.0.0.1');
  } catch {
    return false;
  }
}

function trimTrailingSlash(value: string): string {
  return value.replace(/\/+$/, '');
}

function parseCognito(raw: unknown, errors: string[]): CognitoConfig | undefined {
  if (!isRecord(raw)) {
    errors.push('cognito: required when authProvider is "cognito".');
    return undefined;
  }
  const before = errors.length;
  for (const key of ['authority', 'clientId', 'domain'] as const) {
    if (isUnusableValue(raw[key])) errors.push(`cognito.${key}: missing or still a placeholder.`);
  }
  for (const key of ['authority', 'domain'] as const) {
    const value = raw[key];
    if (typeof value === 'string' && !isUnusableValue(value) && !isHttpsUrl(value.trim())) {
      errors.push(`cognito.${key}: must be an https URL.`);
    }
  }
  let scopes = DEFAULT_COGNITO_SCOPES;
  if (raw.scopes !== undefined) {
    if (Array.isArray(raw.scopes) && raw.scopes.every((s) => typeof s === 'string' && s.trim() !== '')) {
      scopes = raw.scopes.map((s) => (s as string).trim());
    } else {
      errors.push('cognito.scopes: must be an array of non-empty strings.');
    }
  }
  if (!scopes.includes('openid')) errors.push('cognito.scopes: must include "openid".');
  if (errors.length > before) return undefined;
  return {
    authority: trimTrailingSlash((raw.authority as string).trim()),
    clientId: (raw.clientId as string).trim(),
    domain: trimTrailingSlash((raw.domain as string).trim()),
    scopes,
  };
}

function parseEntra(raw: unknown, errors: string[]): EntraConfig | undefined {
  if (!isRecord(raw)) {
    errors.push('entra: required when authProvider is "entra".');
    return undefined;
  }
  const before = errors.length;
  for (const key of ['tenantId', 'clientId', 'apiScope'] as const) {
    if (isUnusableValue(raw[key])) errors.push(`entra.${key}: missing or still a placeholder.`);
  }
  if (errors.length > before) return undefined;
  return {
    tenantId: (raw.tenantId as string).trim(),
    clientId: (raw.clientId as string).trim(),
    apiScope: (raw.apiScope as string).trim(),
  };
}

const BRANCH = /^[A-Za-z0-9][A-Za-z0-9._/-]{0,99}$/;
const PATH_TEMPLATE = /^[A-Za-z0-9._{}-]+(\/[A-Za-z0-9._{}-]+)*$/;
/**
 * The address of a repository page and nothing more: a host, an owner and a repository. The
 * portal stack applies the same pattern when it writes the file. The text itself is matched,
 * because the link is built from the text: a URL parser accepts and hides what the pattern
 * refuses, such as a bare `?` or `#` at the end, an encoded slash, or a backslash.
 */
const WEB_URL = /^https:\/\/[A-Za-z0-9.-]+(:[0-9]{1,5})?\/[A-Za-z0-9._-]+\/[A-Za-z0-9._-]+$/;

/**
 * The optional repository block. It only feeds a link on the onboarding page, so a block that
 * is present and wrong does not stop the portal: the problems are returned, no repository is,
 * and the page says that the link is not offered and why. An absent block is not a problem.
 */
export function parseOnboardingRepository(raw: unknown): { repository?: OnboardingRepository; problems: string[] } {
  if (raw === undefined || raw === null) return { problems: [] };
  if (!isRecord(raw)) return { problems: ['onboardingRepository: must be an object, or absent.'] };
  const problems: string[] = [];
  if (raw.provider !== 'github') problems.push('onboardingRepository.provider: must be "github".');
  let webUrl = '';
  if (isUnusableValue(raw.webUrl)) {
    problems.push('onboardingRepository.webUrl: missing or still a placeholder.');
  } else {
    webUrl = trimTrailingSlash((raw.webUrl as string).trim());
    let url: URL | null = null;
    try {
      url = new URL(webUrl);
    } catch {
      url = null;
    }
    // https only, no loopback exception: the link is opened by a person, not called by the page.
    // A "?" or "#" with nothing after it is a query or a fragment too, and the parser reports neither.
    if (!url || url.protocol !== 'https:' || url.username || url.password || url.search || url.hash || /[?#]/.test(webUrl)) {
      problems.push('onboardingRepository.webUrl: must be an https URL without credentials, query or fragment.');
    } else if (url.pathname.split('/').filter(Boolean).length !== 2 || url.pathname.endsWith('.git') || !WEB_URL.test(webUrl)) {
      // The address of the repository's page: an owner and a repository, nothing after them,
      // and written out plainly, since the link is this text with a path added.
      problems.push('onboardingRepository.webUrl: must be the address of the repository page, as https://<host>/<owner>/<repository>.');
    }
  }
  let branch = DEFAULT_ONBOARDING_BRANCH;
  if (raw.branch !== undefined && raw.branch !== null) {
    const value = typeof raw.branch === 'string' ? raw.branch.trim() : '';
    if (BRANCH.test(value) && !value.includes('..') && !value.includes('//') && !value.endsWith('/')) branch = value;
    else problems.push('onboardingRepository.branch: must be a branch name of letters, digits, ".", "_", "-" and "/".');
  }
  let pathTemplate = DEFAULT_ONBOARDING_PATH_TEMPLATE;
  if (raw.pathTemplate !== undefined && raw.pathTemplate !== null) {
    const value = typeof raw.pathTemplate === 'string' ? raw.pathTemplate.trim() : '';
    const names = [...value.matchAll(/\{([^}]*)\}/g)].map((m) => m[1]);
    const ok =
      PATH_TEMPLATE.test(value) &&
      !value.split('/').some((part) => part === '.' || part === '..') &&
      value.replace(/\{[^}]*\}/g, '').match(/[{}]/) === null &&
      names.every((n) => n === 'tenantId' || n === 'agentId') &&
      names.includes('agentId');
    if (ok) pathTemplate = value;
    else {
      problems.push(
        'onboardingRepository.pathTemplate: must be a relative path that contains {agentId}, and may contain {tenantId}, for example "onboarding/{tenantId}/{agentId}.json".',
      );
    }
  }
  if (problems.length > 0) return { problems };
  return { repository: { provider: 'github', webUrl, branch, pathTemplate }, problems: [] };
}

/** Validates a parsed `config.json`. Pure: no I/O, never throws. */
export function parseRuntimeConfig(raw: unknown): { config: RuntimeConfig } | { errors: string[] } {
  if (!isRecord(raw)) return { errors: ['The configuration file must contain a JSON object.'] };
  const errors: string[] = [];

  let apiBaseUrl = '';
  if (typeof raw.apiBaseUrl !== 'string' || isUnusableValue(raw.apiBaseUrl)) {
    errors.push('apiBaseUrl: missing or still a placeholder.');
  } else {
    apiBaseUrl = trimTrailingSlash(raw.apiBaseUrl.trim());
    const sameOrigin = apiBaseUrl.startsWith('/') && !apiBaseUrl.startsWith('//');
    if (!sameOrigin && !isHttpsUrl(apiBaseUrl)) {
      errors.push('apiBaseUrl: must be an https URL or a same-origin path such as "/api/v1".');
    }
  }

  const provider = raw.authProvider;
  let cognito: CognitoConfig | undefined;
  let entra: EntraConfig | undefined;
  if (provider === 'cognito') {
    cognito = parseCognito(raw.cognito, errors);
  } else if (provider === 'entra') {
    entra = parseEntra(raw.entra, errors);
  } else {
    errors.push('authProvider: must be "cognito" or "entra".');
  }

  // The wording of the sign-in page, and nothing else. Anything other than the boolean `true`
  // leaves it off, a missing key included: the page is then worded for the provider by name.
  // It qualifies the user pool only, so it is not carried beside Microsoft Entra ID, which is
  // the organization's own identity source already and is named as such.
  const federatedSignIn = raw.federatedSignIn === true;

  let environment: PortalEnvironment = 'nonprod';
  if (raw.environment !== undefined) {
    if (raw.environment === 'nonprod' || raw.environment === 'prod') environment = raw.environment;
    else errors.push('environment: must be "nonprod" or "prod".');
  }

  // Milestone 1 is read-only whatever the file says; the flag is carried so later milestones
  // can gate on it. Only an explicit `false` turns it off.
  const features = isRecord(raw.features) ? raw.features : {};
  const readOnly = features.readOnly !== false;
  // The only feature that issues writes. Anything other than the boolean `true` leaves it off.
  const governedActions = features.governedActions === true;
  // A menu entry only. Anything other than the boolean `true` leaves it out.
  const cost = features.cost === true;
  // The two governed decisions that are switched on apart from the rest. Anything other than
  // the boolean `true` leaves one off. Each belongs to the governed actions (the stack refuses
  // one without them), so neither is carried into the configuration without them.
  const releaseApproval = features.releaseApproval === true;
  const changeProposals = features.changeProposals === true;
  // Optional, and never an error of the file: see `parseOnboardingRepository`.
  const onboarding = parseOnboardingRepository(raw.onboardingRepository);

  if (errors.length > 0) return { errors };
  return {
    config: {
      apiBaseUrl,
      authProvider: provider as AuthProviderName,
      ...(cognito ? { cognito } : {}),
      ...(entra ? { entra } : {}),
      ...(provider === 'cognito' && federatedSignIn ? { federatedSignIn: true } : {}),
      environment,
      features: {
        readOnly,
        governedActions,
        ...(cost ? { cost: true } : {}),
        ...(governedActions && releaseApproval ? { releaseApproval: true } : {}),
        ...(governedActions && changeProposals ? { changeProposals: true } : {}),
      },
      ...(onboarding.repository ? { onboardingRepository: onboarding.repository } : {}),
      ...(onboarding.problems.length > 0 ? { onboardingRepositoryProblems: onboarding.problems } : {}),
    },
  };
}

type FetchLike = (input: string, init?: { cache?: RequestCache }) => Promise<{
  ok: boolean;
  status: number;
  text: () => Promise<string>;
}>;

/**
 * Loads the first configuration file that exists and parses as JSON.
 *
 * A static host that falls back to `index.html` answers 200 with HTML for a missing file, so
 * "exists" means "parses as JSON", not "status 200". A file that parses but fails validation is
 * reported as is: falling through to the next path would hide a broken deployment behind a
 * developer's local file.
 */
export async function loadRuntimeConfig(
  fetchImpl: FetchLike = (input, init) => fetch(input, init),
  paths: readonly string[] = CONFIG_PATHS,
): Promise<ConfigResult> {
  const notes: string[] = [];
  for (const path of paths) {
    let body: string;
    try {
      const response = await fetchImpl(path, { cache: 'no-store' });
      if (!response.ok) {
        notes.push(`${path}: not found (HTTP ${response.status}).`);
        continue;
      }
      body = await response.text();
    } catch {
      notes.push(`${path}: could not be fetched.`);
      continue;
    }
    let parsed: unknown;
    try {
      parsed = JSON.parse(body);
    } catch {
      notes.push(`${path}: not found, or not valid JSON.`);
      continue;
    }
    const result = parseRuntimeConfig(parsed);
    if ('errors' in result) {
      return { ok: false, errors: result.errors.map((e) => `${path} · ${e}`) };
    }
    return { ok: true, config: result.config, source: path };
  }
  return { ok: false, errors: notes };
}

let active: RuntimeConfig | null = null;

/** Called once by the entry point, after a successful load and before React renders. */
export function setRuntimeConfig(config: RuntimeConfig): void {
  active = config;
}

/** The loaded configuration, or `null` before the entry point has set it. */
export function getRuntimeConfig(): RuntimeConfig | null {
  return active;
}
