/**
 * Frequently asked questions, seeded from README notices. Every answer cites at
 * least one repository source.
 */
import type { ProjectId } from './data';
import type { Source } from './facts';
import { ISSUES_URL, VULN_REPORT_URL, WORKSHOP_URL, WORKSHOP_LINK_LABEL } from './links';
import { ADOPT_PATH, BRIEF_PATH, BUILD_DAY_PATH, SELF_CHECK_PATH } from '../paths';

/** An external link offered with an answer. */
export interface FaqLink {
  /** Visible label. */
  label: string;
  /** Absolute URL or site route. */
  href: string;
}

/** One question and answer. */
export interface FaqEntry {
  /** Stable id for anchors. */
  id: string;
  /** The question. */
  question: string;
  /** Plain-language answer. */
  answer: string;
  /** Repository sources the answer rests on (at least one). */
  sources: Source[];
  /** Projects the question concerns; empty for repository-wide questions. */
  projectIds: ProjectId[];
  /** Optional links (site routes or external). */
  links?: FaqLink[];
}

const ROOT_README = 'README.md';
const SITE_README = 'docs-site/README.md';
const CONTRIBUTING = 'CONTRIBUTING.md';
const WORKSHOP_GUIDE = 'workshop-building-agentic-ai-platform/content/index.en.md';
const WORKSHOP_INTRO = 'workshop-building-agentic-ai-platform/content/introduction/index.en.md';
const WORKSHOP_SELF_PACED_PAGE = 'workshop-building-agentic-ai-platform/content/introduction/getting-started/self-service.en.md';
const SELF_SERVICE_README = 'Agentic-ai-self-service/README.md';
const SELF_SERVICE_COSTS = 'Agentic-ai-self-service/docs/COSTS.md';
const SELF_SERVICE_DATA_RECOVERY = 'Agentic-ai-self-service/docs/data-recovery.md';
const GATEWAY_README = 'enterprise-mcp-governance-gateway/README.md';

export const faq: FaqEntry[] = [
  {
    id: 'workshop-published',
    question: 'Is the workshop published, and where do I run it?',
    answer:
      'Yes. The workshop is published on AWS Builder Center (Workshop Studio). Open it there to follow the guide. At an AWS event the account is provided; self-paced, you clone this repository and run one deploy script in your own account. The workshop content is not reproduced on this site.',
    sources: [
      { file: ROOT_README, quote: 'in the AWS workshop catalog, listed on [AWS Builder Center]' },
    ],
    projectIds: ['workshop'],
    links: [{ label: WORKSHOP_LINK_LABEL, href: WORKSHOP_URL }],
  },
  {
    id: 'costs',
    question: 'What does it cost to run these projects?',
    answer:
      'All four deploy real, billable AWS resources. The workshop estimates about $15 to $30 for a one-day self-paced run in us-west-2. The Self-Service platform infrastructure is estimated at about $0.02 to $0.39 per month at low to moderate usage, excluding agent inference, AgentCore usage, vector stores, the WAF web ACL and the daily table backups that the stack schedules by default. The MCP Gateway and the Blueprint publish no cost figure. Tear down when you finish; the Costs and cleanup page lists what each project documents as staying behind.',
    sources: [
      { file: WORKSHOP_INTRO, heading: 'Cost', quote: 'expect roughly **$15-30 for a one-day run** in `us-west-2`' },
      { file: SELF_SERVICE_COSTS, heading: 'Monthly Cost Estimates', quote: '| **Total** | **~$0.02/mo** | **~$0.39/mo** |' },
      { file: SELF_SERVICE_DATA_RECOVERY, quote: 'by default, including environments named `dev`. The stack schedules daily backups' },
      { file: ROOT_README, heading: 'Costs', quote: '**Tear down resources when finished** using each project\'s cleanup commands.' },
    ],
    projectIds: ['workshop', 'self-service', 'mcp-gateway', 'blueprint'],
    links: [{ label: 'Costs and cleanup', href: '/start/costs-and-cleanup/' }],
  },
  {
    id: 'workshop-other-regions',
    question: 'Can I run the workshop in eu-central-1 or ap-southeast-1?',
    answer:
      'No. The validated regions are us-west-2 (default), us-east-1 and eu-west-1. Elsewhere the AWS Agent Registry control plane is not yet generally available, which breaks Modules 3b and 4. Model access (the Anthropic use-case form) is per account and must cover the region you pick.',
    sources: [
      {
        file: WORKSHOP_SELF_PACED_PAGE,
        heading: 'Region',
        quote: 'one of: us-west-2, us-east-1, eu-west-1',
      },
    ],
    projectIds: ['workshop'],
  },
  {
    id: 'self-service-other-regions',
    question: 'Can I deploy the Self-Service platform outside us-east-1?',
    answer:
      'Only to one of the seven selected release Regions: us-east-1, us-east-2, us-west-2, eu-central-1, eu-west-1, eu-west-2 or eu-west-3. Every other value of AWS_REGION is refused by deploy.sh, by the CDK app at synth, and by the deploy API. Outside us-east-1 the WAF rule set is attached as a REGIONAL web ACL on the Cognito user pool, and the CloudFront distribution runs without an edge ACL unless you pass CLOUDFRONT_WEB_ACL_ARN for one created in us-east-1. Account-global names also get a region suffix. eu-central-1 and eu-west-2 run without managed Web Search, and eu-west-3 also without the AWS Agent Registry; the UI and API disable those features rather than offering them.',
    sources: [
      {
        file: SELF_SERVICE_README,
        heading: 'Deploying to another region',
        quote: 'One `CLOUDFRONT`-scoped WebACL on the CloudFront distribution',
      },
      {
        file: SELF_SERVICE_README,
        heading: 'Deploying to another region',
        quote: 'every other value is refused by `deploy.sh`, by the CDK app at synth, and by the deploy API',
      },
    ],
    projectIds: ['self-service'],
  },
  {
    id: 'self-service-first-sign-in',
    question: 'Why does my new Self-Service user get 403 on every call after signing in?',
    answer:
      'Group membership grants the capability scopes and the API enforces them by default. COGNITO_USERS puts each pre-created user in g-users-default and t-user, so those users can build, deploy and invoke; a user created any other way (for example in the Cognito console) is in no group and gets 403 on every call. Add groups such as g-admins-super, t-admin and registry-admin with the AWS CLI, passing the region you deployed to, then sign out and back in so the new scopes are read from the ID token.',
    sources: [
      { file: SELF_SERVICE_README, quote: 'pre-creates Cognito **users** and puts each one in `g-users-default` + `t-user`' },
      { file: SELF_SERVICE_README, quote: '**Sign out and back in** after changing groups' },
    ],
    projectIds: ['self-service'],
  },
  {
    id: 'gateway-production-ready',
    question: 'Is the MCP Governance Gateway production-ready?',
    answer:
      'No. The README calls it a sample and demonstration stack that is safe to demo but not hardened for production. It lists what to change first. Tighten the gateway-resource IAM scope for multi-gateway accounts. Use ENFORCE without exceptionLevel in production. Add a Cognito pre-token-generation Lambda so role-based policies fire. Set per-Lambda log retention. Federate the pool to your own IdP.',
    sources: [
      { file: GATEWAY_README, heading: 'Security notes', quote: 'is safe to demo, but it is **not hardened for production**' },
    ],
    projectIds: ['mcp-gateway'],
    links: [{ label: 'Support envelope', href: '/reference/support-envelope/' }],
  },
  {
    id: 'gateway-role-policies',
    question: 'Why do role-based Cedar policies never fire in the MCP Gateway demo?',
    answer:
      'Cognito issues two tokens. The gateway validates the access token, which carries sub, username and scope. The custom:role attribute and the email claim live only in the ID token, and the gateway rejects ID tokens because they have no scope claim. So a permit gated on role never matches for demo users; the README documents this as a known limitation and names a pre-token-generation Lambda as the production fix.',
    sources: [
      { file: GATEWAY_README, quote: '`custom:role` never reaches the access token the gateway validates (documented limitation)' },
    ],
    projectIds: ['mcp-gateway'],
  },
  {
    id: 'aws-service',
    question: 'Is this an AWS service or a supported product?',
    answer:
      'No. This is sample code under the MIT-0 license. It is not an AWS service, an AppSec-reviewed product, or a compliance attestation. Review the architecture, security posture and costs before use, and file bugs and feature requests through GitHub issues.',
    sources: [
      { file: ROOT_README, heading: 'What This Is', quote: 'Not an AWS service, AppSec-reviewed product, or compliance attestation.' },
    ],
    projectIds: [],
    links: [{ label: 'GitHub issues', href: ISSUES_URL }],
  },
  {
    id: 'report-security-issue',
    question: 'How do I report a security issue?',
    answer:
      'Use the AWS vulnerability reporting page. Do not open a public GitHub issue for a potential security problem. Each project README repeats this instruction.',
    sources: [
      {
        file: CONTRIBUTING,
        heading: 'Security issue notifications',
        quote: 'notify AWS/Amazon Security via our [vulnerability reporting page]',
      },
    ],
    projectIds: [],
    links: [{ label: 'AWS vulnerability reporting', href: VULN_REPORT_URL }],
  },
  {
    id: 'adopt-with-a-team',
    question: 'Does it take a partner, or AWS, to use these samples?',
    answer:
      'No. Each project is self-contained and can be adopted on its own, from its README. A team can also take the Workshop together in a day, work with a delivery partner, or send the one-page brief to its AWS team before a first conversation. The code is the same on every one of these ways.',
    sources: [
      {
        file: ROOT_README,
        heading: 'What This Is',
        quote: 'Each project is self-contained with its own deployment instructions and can be adopted independently.',
      },
    ],
    projectIds: [],
    links: [
      { label: 'Four ways to adopt', href: ADOPT_PATH },
      { label: 'The idea on one page', href: BRIEF_PATH },
    ],
  },
  {
    id: 'workshop-build-day',
    question: 'Can a team take the Workshop together in one day?',
    answer:
      "Yes. The Workshop's guide puts its longest track at about 3.5 to 4.5 hours of modules, so it fits into a day with breaks. The Workshop page has an agenda for such a day and a list for whoever runs it: the accounts, the Region, the deploy before the day, the cost and the teardown. At an AWS event the account is provided.",
    sources: [
      {
        file: WORKSHOP_GUIDE,
        heading: 'Choose your track',
        quote: 'Modules 1 → 2 → 3a → 3b → 4 → 5 end-to-end | ~3.5–4.5 hrs',
      },
      {
        file: WORKSHOP_GUIDE,
        heading: 'AWS account requirements and costs',
        quote: '**At an AWS Event:** An AWS account will be provided for you at no cost.',
      },
    ],
    projectIds: ['workshop'],
    links: [{ label: 'Run it as a build day', href: BUILD_DAY_PATH }],
  },
  {
    id: 'self-check-answers',
    question: 'Does the readiness self-check store or send my answers?',
    answer:
      "No. The ticks are kept in the memory of the page and nowhere else: no web storage, no cookie and no request. They last while you move between the pages of this site and are gone after a reload. The self-check is a list for a team's own use. It has no levels and it grades nothing.",
    sources: [
      {
        file: SITE_README,
        heading: 'Views of the same content, and the self-check',
        quote: 'with no web storage, no cookie and no request',
      },
    ],
    projectIds: [],
    links: [{ label: 'Production readiness self-check', href: SELF_CHECK_PATH }],
  },
];
