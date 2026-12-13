/**
 * The larger picture the site opens with, and the three questions a platform answers once.
 *
 * Two kinds of text live here, and they follow different rules.
 *
 * - Framing: the picture of an enterprise that uses agents in three ways on one platform, the
 *   three questions, and the "fits when" line of each project. This is the site's own reading, as
 *   the grouping of the four projects on the concept page is. It states nothing about a project
 *   and carries no number.
 * - Statements about a project: every chapter sentence of the Home story, every chapter fact and
 *   every control under a question. Each carries a `source` whose `quote` is a verbatim substring
 *   of the cited repository file. `facts.test.ts` reads this module like every other content
 *   module, and `platformPicture.test.ts` holds the invariants of its shape.
 *
 * Pure data: no React, no imports from components or pages.
 */
import type { JourneyStage, ProjectId } from './data';
import type { Source } from './facts';

const ROOT_README = 'README.md';
const WORKSHOP_README = 'workshop-building-agentic-ai-platform/README.md';
const WORKSHOP_GUIDE = 'workshop-building-agentic-ai-platform/content/index.en.md';
const WORKSHOP_MODULE_2 = 'workshop-building-agentic-ai-platform/content/module-2/index.en.md';
const SELF_SERVICE_README = 'Agentic-ai-self-service/README.md';
const SELF_SERVICE_REGISTRY = 'Agentic-ai-self-service/docs/REGISTRY_AND_RBAC.md';
const SELF_SERVICE_COSTS = 'Agentic-ai-self-service/docs/COSTS.md';
const GATEWAY_README = 'enterprise-mcp-governance-gateway/README.md';
const BLUEPRINT_README = 'enterprise-agentic-ai-platform-blueprint/README.md';

/* ------------------------------------------------------------------ the picture */

/** One of the three ways an enterprise uses agents. */
export interface PictureUse {
  id: 'software' | 'employees' | 'processes';
  /** The kind of work, in two words: the label of its card, and its title in the Home drawing. */
  title: string;
  /** The agents that do it. */
  agents: string;
  /** One or two sentences on what these agents need. */
  text: string;
  /** Ids of the capabilities in `data.ts` that this use needs from the platform. */
  needs: string[];
}

/** The three uses, left to right. */
export const pictureUses: PictureUse[] = [
  {
    id: 'software',
    title: 'Software delivery',
    agents: 'Agents that deliver software',
    text: 'Coding agents move from one laptop to isolated environments in the cloud, where every agent has an identity of its own, access that was granted to it, and a budget.',
    needs: ['runtime', 'identity', 'tool-gateway', 'cost'],
  },
  {
    id: 'employees',
    title: 'Day-to-day work',
    agents: 'Agents for every employee',
    text: 'Assistants draw on agents and tools that are built once, registered with an owner, and shared under the same controls.',
    needs: ['registry', 'tool-gateway', 'policy'],
  },
  {
    id: 'processes',
    title: 'Business processes',
    agents: 'Agents that run a process',
    text: 'A process redesigned around agents runs many of them across systems. Without a platform, every process rebuilds its own controls.',
    needs: ['runtime', 'policy', 'observability', 'delivery'],
  },
];

/** The parts of the picture around the three uses. */
export const picture = {
  /** What the picture shows. Drawn above the frame, where the Home drawing has room for it. */
  heading: {
    label: 'Where the platform sits',
    lines: ['Agents do three kinds of work.', 'They share one governed platform.'],
  },
  /** The frame around everything else. */
  security: {
    label: 'Security throughout',
    text: 'Identity, policy and guardrails are part of the design from the first agent, not something added once a pilot is stuck.',
  },
  /** The bar all three uses land on: the part this repository implements. */
  platform: {
    /** Short label above the title. */
    kicker: 'Shared by all three',
    title: 'The governed platform',
    /** The short list drawn in the Home picture. */
    parts: 'gateways · identity · registries · policy · observability',
    promise: 'Built once · governed in one place',
    text: 'What an agent needs to leave the pilot and run in production: gateways for models and tools, a runtime, identity, registries, policy, delivery, observability and cost attribution, built once and governed in one place.',
    here: 'This repository',
  },
  /** The block under the platform. */
  data: {
    label: 'Data foundation',
    line: 'data that agents are allowed to reach, and can trust',
    text: 'No agent is better than the data it is allowed to reach. Its knowledge bases, its memory and its access to data are designed with the platform, not after it.',
    /** What the samples hold of it, and what stays with the reader. */
    inSamples: 'The samples include Agent Memory; your data estate is yours to bring.',
  },
  /** Says whose reading the picture is. Shown under the figure on the concept page. */
  caption:
    "This picture is this site's reading of where the repository sits, not a structure the project READMEs use. The repository implements one part of it: the platform.",
} as const;

/** Wording of the Home hero that goes with the picture. */
export const homeIntro = {
  eyebrow: 'Enterprise agentic AI samples on AWS',
  lead: 'Agents deliver software, help people in their day-to-day work and run whole processes. These samples show the governed platform they share, built once with Amazon Bedrock and Amazon Bedrock AgentCore. One journey. Four starting points. Scroll to explore.',
  /** The line beside the picture while the intro is on screen. */
  caption: 'Shared capabilities · One connected journey',
} as const;

/** Lead of the concept section, in front of the figure. */
export const conceptLead =
  'The platform is one part of a larger picture. Agents that deliver software, agents that help people in their day-to-day work and agents that run a process all need the same thing underneath: one governed platform, data those agents can trust, and security from the first agent on.';

/* ------------------------------------------------------------------ the concept page's README pointers */

/** The one-line description under the root README's title. */
export const readmeIntroSource: Source = {
  file: ROOT_README,
  heading: 'AI Agent Factory',
  quote: 'Enterprise samples for building, governing, and operating',
};

/** The root README's statement that the four projects are independent and belong together. */
export const readmeWhatThisIsSource: Source = {
  file: ROOT_README,
  heading: 'What This Is',
  quote: 'show how enterprises move from learning to agent operations at scale',
};

/* ------------------------------------------------------------------ the Home story */

/** A short label on a story chapter that states something about its project. */
export interface ChapterFact {
  label: string;
  source: Source;
}

/** The words of one story chapter that state something about its project. */
export interface StoryChapterCopy {
  /** The line beside the picture while the chapter is on screen. */
  caption: string;
  /** The chapter's sentences, after the project name. */
  description: string;
  /** What backs the description, one pointer per claim. */
  evidence: Source[];
  /** Facts added to the chapter's row of short labels. */
  facts: ChapterFact[];
}

/** One entry per journey stage, which is one entry per project. */
export const storyChapters: Record<JourneyStage, StoryChapterCopy> = {
  learn: {
    caption: 'Learn · Platform patterns hands-on',
    description:
      'See what a shared foundation saves before you commit to one. Build the LLM Gateway, the registries and the Tools Gateway module by module.',
    evidence: [
      { file: WORKSHOP_README, heading: 'Why this workshop', quote: 'observability you would otherwise build yourself' },
      {
        file: WORKSHOP_README,
        heading: "What you'll build",
        quote: 'layer an AgentCore Tools Gateway on top for JWT auth, audit, and guardrails',
      },
    ],
    facts: [
      {
        // The longest track fits into a day. The Workshop page has the agenda for it (`buildDay.ts`).
        label: 'Also as a build day',
        source: {
          file: WORKSHOP_GUIDE,
          heading: 'Choose your track',
          quote: 'Modules 1 → 2 → 3a → 3b → 4 → 5 end-to-end | ~3.5–4.5 hrs',
        },
      },
    ],
  },
  build: {
    caption: 'Build · Begin with what is approved',
    description:
      "A new team does not begin with an empty page. It picks a template from the gallery, or an agent that passed the registry's approval, and gets to a working workflow on a visual canvas without writing infrastructure for each agent.",
    evidence: [
      {
        file: SELF_SERVICE_README,
        heading: 'Key Features',
        quote: 'Six one-click templates, an authenticated self-contained CloudFormation bundle',
      },
      { file: SELF_SERVICE_REGISTRY, quote: 'browse + clone approved entries' },
      {
        file: SELF_SERVICE_COSTS,
        heading: 'AWS Resources Created',
        quote: 'Orchestrates multi-step deployments: validate ->',
      },
    ],
    facts: [
      {
        label: 'Six templates',
        source: {
          file: SELF_SERVICE_README,
          heading: 'Key Features',
          quote: 'Six one-click templates, an authenticated self-contained CloudFormation bundle',
        },
      },
    ],
  },
  govern: {
    caption: 'Govern · Control first, then the use case',
    description:
      'Control comes first, the use case second. One governed front door for your MCP tools: JWT authentication, Cedar policies in ENFORCE mode, interceptors and a Guardrail, with a decision and an audit record for every call. Your agents keep running where they run today.',
    evidence: [
      { file: GATEWAY_README, quote: 'It gives an enterprise a single, governed' },
      {
        file: GATEWAY_README,
        heading: '3. See the audit trail',
        quote: 'one structured `request_audit` record per call (user, tool, args keys)',
      },
      { file: GATEWAY_README, quote: 'behind one MCP URL that an MCP client (e.g. Kiro) connects to.' },
    ],
    facts: [
      {
        // Holds only while every route in adoptionRoutes.ts names the MCP Gateway; a test there says so.
        label: 'On any route',
        source: { file: GATEWAY_README, quote: 'behind one MCP URL that an MCP client (e.g. Kiro) connects to.' },
      },
    ],
  },
  scale: {
    caption: 'Scale · Built once, governed in one place',
    description:
      'A multi-account reference where the shared layer exists once: model access, the registry, policy, release gates and fleet telemetry. Each workstream inherits it and rebuilds nothing. An optional portal shows one inventory of every agent.',
    evidence: [
      {
        file: BLUEPRINT_README,
        heading: '2.2 Agent Factory control plane',
        quote: 'The Platform account is operated as an internal product',
      },
      {
        file: BLUEPRINT_README,
        heading: '1. Overview',
        quote: 'It is created from the same baseline and connected to the same platform contracts',
      },
      {
        file: BLUEPRINT_README,
        heading: '1. Overview',
        quote: 'one inventory of every agent with its owner, state and risk level',
      },
    ],
    facts: [
      {
        label: 'Operate the fleet',
        source: {
          file: BLUEPRINT_README,
          heading: '1. Overview',
          quote: 'one inventory of every agent with its owner, state and risk level',
        },
      },
    ],
  },
};

/* ------------------------------------------------------------------ the project tiles */

/** The situation each project fits, in the reader's words. Framing: no number, no fact. */
export const fitsWhen: Record<ProjectId, string> = {
  workshop: 'You want to see the whole platform before you choose a route.',
  'self-service': 'Teams should ship agents without writing infrastructure for each one.',
  'mcp-gateway': 'Your agents already run somewhere, and tools need control first.',
  blueprint: 'Pilots are running, and no shared platform exists yet.',
};

/* ------------------------------------------------------------------ why the platform comes first */

/** One control the samples have, under one of the three questions. */
export interface PlatformControl {
  /** The control in one short sentence of this site. */
  text: string;
  /** The projects where the control can be seen. */
  projectIds: ProjectId[];
  /** Set when the control needs something a deployment has to switch on. */
  condition?: string;
  /** The line of the repository that states it. */
  source: Source;
}

/** One of the three questions that stop a pilot, with the controls that answer it. */
export interface PlatformQuestion {
  id: 'readiness' | 'cost' | 'governance';
  title: string;
  /** Stage colour of the card. */
  stage: JourneyStage;
  /**
   * Ids of the capabilities in `data.ts` that the question is about. Framing, like `needs` above:
   * a project page reads from it which questions the project has something to show for.
   */
  capabilityIds: string[];
  controls: PlatformControl[];
}

export const platformQuestionsLead =
  'Pilots rarely stall on the model. They stall on three questions that every agent raises again, and teams ask for control before they ask for use cases. The samples answer each question once, in a shared layer.';

/** Says which part is the site's reading and which part is in the repository. */
export const platformQuestionsNote =
  "The three questions are this site's reading. Each control under them is in the repository, and its link opens the file that states it.";

export const platformQuestions: PlatformQuestion[] = [
  {
    id: 'readiness',
    title: 'Production readiness',
    stage: 'scale',
    capabilityIds: ['runtime', 'delivery'],
    controls: [
      {
        text: 'Change reaches production only through a pipeline',
        projectIds: ['blueprint'],
        source: {
          file: BLUEPRINT_README,
          heading: '2.6 Trust, resilience, and blast-radius boundaries',
          quote: 'Pipeline-only writes and exact account/Region context',
        },
      },
      {
        text: 'A release needs evaluation results, not only a green build',
        projectIds: ['blueprint'],
        source: {
          file: BLUEPRINT_README,
          heading: '1.2 How an engineer ships an agent',
          quote: 'A human reviews evidence rather than a generic',
        },
      },
      {
        text: 'One agent can be stopped without touching the others',
        projectIds: ['blueprint'],
        condition: 'with the optional portal, where a cell grants it',
        source: {
          file: BLUEPRINT_README,
          heading: '9.3 Incident ownership',
          quote: "one deny statement on the Runtime's resource policy refuses every invocation",
        },
      },
    ],
  },
  {
    id: 'cost',
    title: 'Cost',
    stage: 'learn',
    capabilityIds: ['llm-gateway', 'cost'],
    controls: [
      {
        text: 'Spend is attributed to an application, an agent and a tenant',
        projectIds: ['blueprint'],
        source: {
          file: BLUEPRINT_README,
          heading: '10.1 Control summary',
          quote: 'Five allocation tags: `application-id`, `agent-id`, `tenant-id`, `cost-centre`, and `environment`.',
        },
      },
      {
        text: 'Model traffic passes one gateway with budgets and limits',
        projectIds: ['workshop'],
        source: {
          file: WORKSHOP_MODULE_2,
          heading: 'The solution: LiteLLM proxy',
          quote: 'Per-team/per-key budgets, rate limiting, and spend tracking',
        },
      },
      {
        text: 'The shared layer is built once, not once per agent',
        projectIds: ['blueprint'],
        source: {
          file: BLUEPRINT_README,
          heading: '1.1 What the platform solves at enterprise scale',
          quote: 'Teams start from supported patterns instead of assembling infrastructure from scratch',
        },
      },
    ],
  },
  {
    id: 'governance',
    title: 'Governance',
    stage: 'govern',
    capabilityIds: ['tool-gateway', 'registry', 'policy'],
    controls: [
      {
        text: 'A tool call is denied unless a policy allows it',
        projectIds: ['mcp-gateway'],
        // The quote sits two levels down; its own subsection heading has a dash this site does not use.
        source: {
          file: GATEWAY_README,
          heading: 'Hands-on governance walkthrough (the real test)',
          quote: 'No policy applies to the request (denied by default)',
        },
      },
      {
        text: 'Approval comes from someone other than the author',
        projectIds: ['blueprint'],
        condition: 'with the optional portal and its governed actions',
        source: {
          file: BLUEPRINT_README,
          heading: 'Agent Factory Portal envelope (opt-in)',
          quote: 'a submitter cannot approve their own record even with the `platform` role',
        },
      },
      {
        text: 'An audit record shows who called which tool, for every call',
        projectIds: ['mcp-gateway'],
        source: {
          file: GATEWAY_README,
          heading: '3. See the audit trail',
          quote: 'one structured `request_audit` record per call (user, tool, args keys)',
        },
      },
    ],
  },
];
