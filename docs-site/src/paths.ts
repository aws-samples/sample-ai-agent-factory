/**
 * Canonical site routes (always with a trailing slash). Use these constants in
 * <Link to> so URLs match the prerendered directories and canonical tags.
 */
export const PATHS = {
  home: '/',
  start: '/start/',
  whichProject: '/start/which-project/',
  prerequisites: '/start/prerequisites/',
  costsAndCleanup: '/start/costs-and-cleanup/',
  faq: '/start/faq/',
  conceptsAgentFactory: '/concepts/agent-factory/',
  conceptsCapabilityContracts: '/concepts/capability-contracts/',
  conceptsArchitecture: '/concepts/architecture/',
  conceptsGlossary: '/concepts/glossary/',
  projects: '/projects/',
  mcpGatewayPolicies: '/projects/mcp-gateway/policies/',
  referenceSecurity: '/reference/security/',
  referenceSupportEnvelope: '/reference/support-envelope/',
  contributing: '/contributing/',
} as const;

/** The self-check on the Security page: its fragment, and the address other pages link to. */
export const SELF_CHECK_ID = 'self-check';
export const SELF_CHECK_PATH = `${PATHS.referenceSecurity}#${SELF_CHECK_ID}`;

export function projectPath(projectId: string): string {
  return `/projects/${projectId}/`;
}

/** "Four ways to adopt" on Get started, and the phases inside it. */
export const ADOPT_ID = 'adopt';
export const ADOPT_PATH = `${PATHS.start}#${ADOPT_ID}`;
export const ADOPT_PHASES_ID = 'phases';
export const ADOPT_PHASES_PATH = `${PATHS.start}#${ADOPT_PHASES_ID}`;

/** The brief on the concept page: its section, and the sheet inside it that its Print button prints. */
export const BRIEF_ID = 'brief';
export const BRIEF_PATH = `${PATHS.conceptsAgentFactory}#${BRIEF_ID}`;
export const BRIEF_SHEET_ID = 'brief-sheet';

/** The build day on the Workshop page. */
export const BUILD_DAY_ID = 'build-day';
export const BUILD_DAY_PATH = `${projectPath('workshop')}#${BUILD_DAY_ID}`;

export function projectReadmePath(projectId: string): string {
  return `/projects/${projectId}/readme/`;
}

/** Legacy hash-router paths and their canonical replacements. */
export const REDIRECTS: Readonly<Record<string, string>> = {
  '/choose-a-path': PATHS.whichProject,
  '/how-it-works': PATHS.conceptsAgentFactory,
  '/capabilities': PATHS.conceptsCapabilityContracts,
  '/architecture': PATHS.conceptsArchitecture,
  '/security': PATHS.referenceSecurity,
  '/getting-started': PATHS.start,
};

/** Route path (no leading or trailing slash) for a React Router route object. */
export function routePattern(path: string): string {
  return path.replace(/^\/+/, '').replace(/\/+$/, '');
}
