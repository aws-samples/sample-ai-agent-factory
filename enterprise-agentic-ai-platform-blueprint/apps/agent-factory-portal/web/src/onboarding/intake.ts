// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import type { GoldenPathCatalog } from '../api/client';
import { catalogDay, findPath, findVersion, unselectableReason } from '../components/developer/goldenPathView';
import { DEFAULT_ONBOARDING_PATH_TEMPLATE, type OnboardingRepository } from '../config/runtimeConfig';

/**
 * The onboarding intake. Everything here runs in the browser: no request is made, nothing is
 * created in any account, and the portal holds no repository credential. The result is a
 * descriptor file, the command that scaffolds the repository, text for a pull request, and,
 * when the deployment names a repository, a link to that host's own new-file page.
 *
 * The identifier patterns are those of `agenticai init` (packages/developer-cli/src/init.ts),
 * the golden-path name and version patterns are those of the catalog
 * (api/schemas/golden-paths-1.0.json), and the classes and lengths are those of the
 * registration schema. `intake.test.ts` checks every copy, and checks a built descriptor
 * against api/schemas/agent-onboarding-1.0.json.
 */
export const ONBOARDING_SCHEMA = 'agenticai.agent-onboarding/1.0';

export const ONBOARDING_PATTERNS = {
  tenantId: '^[a-z][a-z0-9-]{0,30}$',
  agentId: '^[a-z][a-z0-9-]{0,30}$',
  workstreamId: '^[a-z][a-z0-9-]{0,15}$',
  /** The form of a name and of a version in the golden-path catalog. */
  goldenPathName: '^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$',
  goldenPathVersion: '^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}$',
} as const;

export const SCAFFOLD_KINDS = ['task', 'chatbot', 'langgraph', 'crewai', 'multi-agent'] as const;
export const ONBOARDING_RISK_CLASSES = ['minimal', 'limited', 'high', 'unacceptable'] as const;
export const ONBOARDING_DATA_CLASSIFICATIONS = ['public', 'internal', 'confidential', 'restricted'] as const;

export const ONBOARDING_LENGTHS = {
  ownerGroup: 256,
  costCentre: 128,
  businessPurpose: 2000,
  goldenPathName: 128,
  goldenPathVersion: 64,
  requestedBy: 256,
} as const;

/** The form's state: every input as text. */
export interface OnboardingDraft {
  tenantId: string;
  agentId: string;
  /** Empty means the tenant id, as `agenticai init` does. */
  workstreamId: string;
  goldenPathName: string;
  goldenPathVersion: string;
  /** Taken from the catalog when the golden path is listed there; chosen by hand otherwise. */
  kind: string;
  ownerGroup: string;
  costCentre: string;
  businessPurpose: string;
  riskClass: string;
  dataClassification: string;
}

export type OnboardingField = keyof OnboardingDraft;

export const EMPTY_ONBOARDING: OnboardingDraft = {
  tenantId: '',
  agentId: '',
  workstreamId: '',
  goldenPathName: '',
  goldenPathVersion: '',
  kind: '',
  ownerGroup: '',
  costCentre: '',
  businessPurpose: '',
  riskClass: '',
  dataClassification: '',
};

export const ONBOARDING_LABEL: Record<OnboardingField, string> = {
  tenantId: 'Tenant',
  agentId: 'Agent id',
  workstreamId: 'Workstream id',
  goldenPathName: 'Golden path',
  goldenPathVersion: 'Golden path version',
  kind: 'Kind',
  ownerGroup: 'Owner group',
  costCentre: 'Cost centre',
  businessPurpose: 'Business purpose',
  riskClass: 'Risk class',
  dataClassification: 'Data classification',
};

export type OnboardingErrors = Partial<Record<OnboardingField, string>>;

/** The descriptor a pull request adds. Field order is the order of the file. */
export interface OnboardingDescriptor {
  schema: typeof ONBOARDING_SCHEMA;
  tenantId: string;
  agentId: string;
  workstreamId: string;
  goldenPath: { name: string; version: string };
  kind: string;
  ownerGroup: string;
  costCentre: string;
  businessPurpose: string;
  riskClass: string;
  dataClassification: string;
  requestedBy: string;
  requestedAt: string;
}

const ID_HINT = 'Use lower-case letters, digits and hyphens, starting with a letter (31 characters at most).';
const WORKSTREAM_HINT = 'Use lower-case letters, digits and hyphens, starting with a letter (16 characters at most).';
export const GOLDEN_PATH_NAME_HINT =
  'Use letters, digits, dots, underscores and hyphens, starting with a letter or a digit, for example agenticai-task-agent.';
export const GOLDEN_PATH_VERSION_HINT =
  'Use letters, digits, dots, underscores, plus signs and hyphens, starting with a letter or a digit, for example 1.0.0.';

function matches(pattern: string, value: string): boolean {
  return new RegExp(pattern).test(value);
}

/** The workstream id the descriptor carries: the one entered, else the tenant id. */
export function effectiveWorkstreamId(draft: Pick<OnboardingDraft, 'workstreamId' | 'tenantId'>): string {
  return draft.workstreamId.trim() || draft.tenantId.trim();
}

/** The kind of the chosen golden path when the catalog lists it and names a known kind, else null. */
export function catalogKind(catalog: Pick<GoldenPathCatalog, 'paths'> | null | undefined, name: string): string | null {
  const kind = findPath(catalog, name.trim())?.kind ?? '';
  return (SCAFFOLD_KINDS as readonly string[]).includes(kind) ? kind : null;
}

/**
 * Validates the intake. An empty result means valid. With a catalog, the golden path and its
 * version must be listed, and the version must be released and not unsupported on the day the
 * catalog speaks of (`now` is used only when the catalog names no day). Without a catalog (an
 * API that does not serve it) they are typed by hand, and must still have the form a catalog
 * entry has, so that a descriptor reads the same whichever way it was made.
 */
export function validateOnboarding(
  draft: OnboardingDraft,
  catalog: Pick<GoldenPathCatalog, 'paths' | 'generated_at'> | null | undefined,
  now: Date = new Date(),
): OnboardingErrors {
  const errors: OnboardingErrors = {};
  const v = (field: OnboardingField) => draft[field].trim();

  for (const field of ['tenantId', 'agentId'] as const) {
    if (!v(field)) errors[field] = `${ONBOARDING_LABEL[field]} is required.`;
    else if (!matches(ONBOARDING_PATTERNS[field], v(field))) errors[field] = ID_HINT;
  }
  const workstream = effectiveWorkstreamId(draft);
  if (v('workstreamId')) {
    if (!matches(ONBOARDING_PATTERNS.workstreamId, v('workstreamId'))) errors.workstreamId = WORKSTREAM_HINT;
  } else if (workstream && !errors.tenantId && !matches(ONBOARDING_PATTERNS.workstreamId, workstream)) {
    errors.workstreamId = 'Enter a workstream id: the tenant id is too long to be used as one (16 characters at most).';
  }

  const name = v('goldenPathName');
  const version = v('goldenPathVersion');
  if (!name) errors.goldenPathName = 'Choose a golden path.';
  else if (name.length > ONBOARDING_LENGTHS.goldenPathName) errors.goldenPathName = `Golden path must be ${ONBOARDING_LENGTHS.goldenPathName} characters or fewer.`;
  else if (!matches(ONBOARDING_PATTERNS.goldenPathName, name)) errors.goldenPathName = GOLDEN_PATH_NAME_HINT;
  if (!version) errors.goldenPathVersion = 'Choose a version.';
  else if (version.length > ONBOARDING_LENGTHS.goldenPathVersion) {
    errors.goldenPathVersion = `Golden path version must be ${ONBOARDING_LENGTHS.goldenPathVersion} characters or fewer.`;
  } else if (!matches(ONBOARDING_PATTERNS.goldenPathVersion, version)) errors.goldenPathVersion = GOLDEN_PATH_VERSION_HINT;
  if (catalog && name && !errors.goldenPathName) {
    const path = findPath(catalog, name);
    if (!path) errors.goldenPathName = 'Choose a golden path from the catalog.';
    else if (version && !errors.goldenPathVersion) {
      const listed = findVersion(path, version);
      const refused = listed ? unselectableReason(listed, catalogDay(catalog, now)) : null;
      if (!listed) errors.goldenPathVersion = 'Choose a version the catalog lists for this golden path.';
      else if (refused) errors.goldenPathVersion = refused;
    }
  }
  const kind = catalogKind(catalog, name) ?? v('kind');
  if (!(SCAFFOLD_KINDS as readonly string[]).includes(kind)) errors.kind = 'Choose the kind of agent to scaffold.';

  for (const field of ['ownerGroup', 'costCentre', 'businessPurpose'] as const) {
    const max = ONBOARDING_LENGTHS[field];
    if (!v(field)) errors[field] = `${ONBOARDING_LABEL[field]} is required.`;
    else if (v(field).length > max) errors[field] = `${ONBOARDING_LABEL[field]} must be ${max} characters or fewer.`;
  }
  if (!(ONBOARDING_RISK_CLASSES as readonly string[]).includes(draft.riskClass)) errors.riskClass = 'Choose a risk class.';
  if (!(ONBOARDING_DATA_CLASSIFICATIONS as readonly string[]).includes(draft.dataClassification)) {
    errors.dataClassification = 'Choose a data classification.';
  }
  return errors;
}

/** A link longer than this is not offered: hosts and browsers cut long addresses. The download is the contract. */
export const MAX_PULL_REQUEST_URL_LENGTH = 6000;

/** The descriptor's path in the repository, from the deployment's template. */
export function descriptorPath(template: string, tenantId: string, agentId: string): string {
  return template.replace(/\{tenantId\}/g, tenantId).replace(/\{agentId\}/g, agentId);
}

/**
 * The address of the repository host's new-file page with the path and the content filled in.
 * The person opens it signed in to the host as themselves, commits to a branch and opens the
 * pull request there. Null when the address would be longer than the limit.
 */
export function pullRequestUrl(repository: OnboardingRepository, path: string, content: string): string | null {
  const branch = repository.branch.split('/').map(encodeURIComponent).join('/');
  const url = `${repository.webUrl.replace(/\/+$/, '')}/new/${branch}?filename=${encodeURIComponent(path)}&value=${encodeURIComponent(content)}`;
  return url.length <= MAX_PULL_REQUEST_URL_LENGTH ? url : null;
}

const SHELL_SAFE = /^[A-Za-z0-9._/:@+-]+$/;

/** A value as one shell word: as it is when it needs no quoting, in single quotes otherwise. */
export function shellWord(value: string): string {
  return SHELL_SAFE.test(value) ? value : `'${value.replace(/'/g, `'\\''`)}'`;
}

function oneLine(value: string): string {
  return value.replace(/\s+/g, ' ').trim();
}

/** A UTC time to the second, `YYYY-MM-DDTHH:MM:SSZ`, as the API writes its own timestamps. */
export function utcSeconds(date: Date): string {
  return `${date.toISOString().slice(0, 19)}Z`;
}

/** A value inside a markdown code span: one line, and no backtick that would close the span. */
function code(value: string): string {
  return `\`${oneLine(value).replace(/`/g, "'")}\``;
}

/** The fields of a registration the intake already answered, for "Start the registration". */
export interface RegistrationPrefill {
  tenantId: string;
  agentId: string;
  ownerGroup: string;
  costCentre: string;
  businessPurpose: string;
  riskClass: string;
  dataClassification: string;
  goldenPathName: string;
  goldenPathVersion: string;
  framework: string;
}

export interface OnboardingResult {
  descriptor: OnboardingDescriptor;
  /** The file content: the descriptor as indented JSON with a final newline. */
  descriptorJson: string;
  /** Where the descriptor goes in the repository. */
  path: string;
  /** The name of the downloaded file. */
  filename: string;
  /** The command that scaffolds the agent repository. */
  initCommand: string;
  /** The two arguments the Workload pipeline passes to `publish_agent_record.py`. */
  publishArguments: string;
  pullRequestTitle: string;
  /** Markdown for the pull request description. */
  pullRequestText: string;
  /** The pre-filled link, or null: see `pullRequestLink`. */
  pullRequestUrl: string | null;
  /** Why there is no link: no repository is configured, or the link would be too long. Null when there is one. */
  pullRequestLink: 'no_repository' | 'too_long' | null;
  registrationPrefill: RegistrationPrefill;
}

export const NEXT_STEPS: readonly string[] = [
  'The Platform team reviews this pull request. Merging it creates nothing by itself.',
  'The team scaffolds its repository with the command below and resolves one Registry context file per environment (README section 6.5).',
  'The Workload pipeline root is deployed. It creates the Workstream roles and pauses at GatewayPermissionReady.',
  'The Platform pipeline is updated with the gateway service role ARNs and run; only then is GatewayPermissionReady approved.',
  'The Workload pipeline deploys nonproduction, runs the evaluation gate and pauses before production for approval.',
];

/**
 * Builds everything the intake hands over. Call it with a draft that `validateOnboarding`
 * accepted. `requestedBy` is the caller's label as the portal shows it; `now` is the clock.
 */
export function buildOnboarding(
  draft: OnboardingDraft,
  catalog: Pick<GoldenPathCatalog, 'paths'> | null | undefined,
  repository: OnboardingRepository | null | undefined,
  context: { requestedBy: string; now: Date },
): OnboardingResult {
  const t = (field: OnboardingField) => draft[field].trim();
  const name = t('goldenPathName');
  const version = t('goldenPathVersion');
  const kind = catalogKind(catalog, name) ?? t('kind');
  const descriptor: OnboardingDescriptor = {
    schema: ONBOARDING_SCHEMA,
    tenantId: t('tenantId'),
    agentId: t('agentId'),
    workstreamId: effectiveWorkstreamId(draft),
    goldenPath: { name, version },
    kind,
    ownerGroup: t('ownerGroup'),
    costCentre: t('costCentre'),
    businessPurpose: t('businessPurpose'),
    riskClass: draft.riskClass,
    dataClassification: draft.dataClassification,
    requestedBy: oneLine(context.requestedBy).slice(0, ONBOARDING_LENGTHS.requestedBy) || 'not known',
    requestedAt: utcSeconds(context.now),
  };
  const descriptorJson = `${JSON.stringify(descriptor, null, 2)}\n`;
  const path = descriptorPath(repository?.pathTemplate ?? DEFAULT_ONBOARDING_PATH_TEMPLATE, descriptor.tenantId, descriptor.agentId);
  const filename = path.split('/').pop() || `${descriptor.agentId}.json`;

  // Every value is one shell word. What the form accepts needs no quoting; nothing else is trusted to.
  const initCommand = `agenticai init ${shellWord(descriptor.tenantId)} ${shellWord(descriptor.agentId)} --workstream ${shellWord(descriptor.workstreamId)} --kind ${shellWord(kind)}`;
  const publishArguments = `--golden-path-name ${shellWord(name)} --golden-path-version ${shellWord(version)}`;

  const pullRequestTitle = `Onboard agent ${descriptor.tenantId}/${descriptor.agentId}`;
  const pullRequestText = [
    `## ${pullRequestTitle}`,
    '',
    `This pull request adds the onboarding descriptor \`${path}\` (schema \`${ONBOARDING_SCHEMA}\`).`,
    'It was prepared in the Agent Factory Portal. The portal created nothing in any account and holds no repository credential.',
    '',
    '### Request',
    '',
    `- Tenant: \`${descriptor.tenantId}\``,
    `- Agent id: \`${descriptor.agentId}\``,
    `- Workstream id: \`${descriptor.workstreamId}\``,
    `- Golden path: ${code(name)} version ${code(version)} (kind ${code(kind)})`,
    `- Owner group: ${oneLine(descriptor.ownerGroup)}`,
    `- Cost centre: ${oneLine(descriptor.costCentre)}`,
    `- Risk class: ${descriptor.riskClass}`,
    `- Data classification: ${descriptor.dataClassification}`,
    `- Business purpose: ${oneLine(descriptor.businessPurpose)}`,
    `- Requested by: ${descriptor.requestedBy} at ${descriptor.requestedAt}`,
    '',
    '### What happens next',
    '',
    ...NEXT_STEPS.map((step, i) => `${i + 1}. ${step}`),
    '',
    '### Commands',
    '',
    '```bash',
    initCommand,
    '```',
    '',
    'The Workload pipeline passes these to `pipelines/publish_agent_record.py`, so that the registry record declares the golden path:',
    '',
    '```text',
    publishArguments,
    '```',
    '',
  ].join('\n');

  const url = repository ? pullRequestUrl(repository, path, descriptorJson) : null;
  return {
    descriptor,
    descriptorJson,
    path,
    filename,
    initCommand,
    publishArguments,
    pullRequestTitle,
    pullRequestText,
    pullRequestUrl: url,
    pullRequestLink: !repository ? 'no_repository' : url ? null : 'too_long',
    registrationPrefill: {
      tenantId: descriptor.tenantId,
      agentId: descriptor.agentId,
      ownerGroup: descriptor.ownerGroup,
      costCentre: descriptor.costCentre,
      businessPurpose: descriptor.businessPurpose,
      riskClass: descriptor.riskClass,
      dataClassification: descriptor.dataClassification,
      goldenPathName: name,
      goldenPathVersion: version,
      framework: (findPath(catalog, name)?.framework ?? '').slice(0, 64),
    },
  };
}

/** What the page says about the missing link, by reason. */
export const PULL_REQUEST_LINK_NOTE: Record<'no_repository' | 'too_long', string> = {
  no_repository:
    'This deployment names no repository for onboarding descriptors. Download the descriptor and open a pull request in the repository your Platform team names.',
  too_long:
    'The descriptor is too long for a pre-filled link. Download it and add it to the repository by hand, at the path shown.',
};

/**
 * Said in place of the "no repository" note when the deployment names a repository whose
 * configuration cannot be used. The problems are those the configuration loader found.
 */
export function unusableRepositoryNote(problems: readonly string[]): string {
  const why = problems.map((problem) => problem.trim()).filter(Boolean).join(' ');
  return `This deployment names a repository for onboarding descriptors, but its configuration cannot be used, so no pre-filled link is offered.${
    why ? ` ${why}` : ''
  } Download the descriptor and open a pull request in the repository your Platform team names.`;
}

/** What the page says when there is no link. Null when there is one. */
export function pullRequestLinkNote(
  reason: OnboardingResult['pullRequestLink'],
  repositoryProblems?: readonly string[] | null,
): string | null {
  if (!reason) return null;
  const problems = repositoryProblems ?? [];
  if (reason === 'no_repository' && problems.length > 0) return unusableRepositoryNote(problems);
  return PULL_REQUEST_LINK_NOTE[reason];
}

/** Said above the form and again with the result. */
export const NOTHING_CREATED_NOTE =
  'Nothing is created in any account, and the portal sends this request nowhere. You open the pull request yourself, signed in to the repository as you. The Platform team reviews it and onboards the Workstream cell through the pipelines.';

/** The key the intake puts the prefill under in the router state of `/registrations/new`. */
export const ONBOARDING_STATE_KEY = 'onboarding';
