/**
 * Known limitations and support-envelope statements per project.
 *
 * Every `text` is copied from the project README (or the named doc) without
 * paraphrase. Where a README sentence runs across lines, the whitespace is
 * normalised; where a bullet continues past an em-dash, the text stops at the
 * sentence boundary before it. Markdown emphasis markers are dropped from the
 * displayed text; the `source.quote` keeps them so the test can match the
 * file verbatim.
 */
import type { ProjectId } from './data';
import type { Source } from './facts';

/** One verbatim limitation (or validated-envelope statement) with its source. */
export interface Limitation {
  /** Stable id for anchors and keys. */
  id: string;
  /** Optional short title (also verbatim, usually the bullet's bold lead). */
  title?: string;
  /** Verbatim README text. */
  text: string;
  /** Where the text lives. */
  source: Source;
}

const WORKSHOP_README = 'workshop-building-agentic-ai-platform/README.md';
const SELF_SERVICE_README = 'Agentic-ai-self-service/README.md';
const SELF_SERVICE_RBAC_ROLLOUT = 'Agentic-ai-self-service/docs/RBAC_ROLLOUT.md';
const GATEWAY_README = 'enterprise-mcp-governance-gateway/README.md';
const BLUEPRINT_README = 'enterprise-agentic-ai-platform-blueprint/README.md';

const BLUEPRINT_OUTSIDE = 'Outside the current envelope';
const BLUEPRINT_VALIDATED = 'Live-validated reference envelope';
const GATEWAY_HARDENING = 'Tracked production hardening (not in this sample)';

export const limitations: Record<ProjectId, Limitation[]> = {
  workshop: [
    {
      id: 'workshop-regions',
      title: 'Region lock',
      text: 'Other regions are not supported',
      source: {
        file: WORKSHOP_README,
        heading: 'Prerequisites (self-paced)',
        quote: '(Other regions are not supported',
      },
    },
    {
      id: 'workshop-registry-control-plane',
      title: 'AWS Agent Registry availability',
      text: 'the AWS Agent Registry control plane is not yet generally available everywhere, which breaks Modules 3b and 4.',
      source: {
        file: WORKSHOP_README,
        heading: 'Prerequisites (self-paced)',
        quote: 'AWS Agent Registry control plane is not yet generally available everywhere,',
      },
    },
    {
      id: 'workshop-model-access',
      title: 'Model access',
      text: 'Serverless Bedrock models enable on first invocation; Anthropic models need a one-time use-case submission per account.',
      source: {
        file: WORKSHOP_README,
        heading: 'Prerequisites (self-paced)',
        quote: 'one-time use case submission per account',
      },
    },
    {
      id: 'workshop-run-in-ide',
      title: 'Where commands run',
      text: 'Run everything in the IDE terminal/notebooks, not your local machine.',
      source: {
        file: WORKSHOP_README,
        quote: '**Run everything in the IDE terminal/notebooks**, not your local machine.',
      },
    },
  ],

  'self-service': [
    {
      id: 'self-service-waf-scope',
      title: 'WAF outside us-east-1',
      text: 'The same rule set as a `REGIONAL` WebACL on the Cognito user pool. The distribution runs without an edge ACL',
      source: {
        file: SELF_SERVICE_README,
        heading: 'Deploying to another region',
        quote: 'The distribution runs without an edge ACL',
      },
    },
    {
      id: 'self-service-release-regions',
      title: 'Seven-Region release envelope',
      text: 'Production deploys to exactly one of seven selected Regions: `us-east-1`, `us-east-2`, `us-west-2`, `eu-central-1`, `eu-west-1`, `eu-west-2` or `eu-west-3`. `deploy.sh`, the CDK app and the deploy API refuse every other Region, including `us-west-1` and every APAC Region. `eu-central-1` and `eu-west-2` run without managed Web Search; `eu-west-3` also has no AWS Agent Registry. Expanding the set requires the Region matrix, feature gates, tests and live certification to change together.',
      source: {
        file: SELF_SERVICE_README,
        heading: 'Deploying to another region',
        quote: 'Set `AWS_REGION` to one of the seven selected release Regions',
      },
    },
    {
      id: 'self-service-rbac-advisory',
      title: 'RBAC enforcement can be switched off',
      text: 'Scope-based RBAC (`services/rbac.py`) ships enforcing by default (`RBAC_ENFORCE=true`). `RBAC_ENFORCE=false ./scripts/deploy.sh` allows every request and logs `RBAC advisory (would-deny): ...` instead; it exists to size the blast radius of an upgrade, not as a long-term posture.',
      source: {
        file: SELF_SERVICE_RBAC_ROLLOUT,
        heading: 'The advisory escape hatch',
        quote: '`RBAC_ENFORCE=false ./scripts/deploy.sh` allows every request',
      },
    },
    {
      id: 'self-service-no-vpc-egress',
      title: 'Control plane has no VPC egress',
      text: 'The proxy must be reachable from the deploy Lambda. The control plane has no VPC egress, so a VPC-private LiteLLM cannot be probed and the deploy will fail at step 3 even though a VPC-mode Runtime could reach it at invoke time.',
      source: {
        file: SELF_SERVICE_README,
        heading: 'As the gateway itself, per agent',
        quote: 'The proxy must be reachable from the deploy Lambda.** The control plane has no',
      },
    },
  ],

  'mcp-gateway': [
    {
      id: 'gateway-not-hardened',
      title: 'Not hardened for production',
      text: 'This is a sample / demonstration stack. It is deployed to a real account and is safe to demo, but it is not hardened for production',
      source: {
        file: GATEWAY_README,
        heading: 'Security notes',
        quote: 'is safe to demo, but it is **not hardened for production**',
      },
    },
    {
      id: 'gateway-access-vs-id-token',
      title: 'Access token versus ID token',
      text: 'Query F is a known demo limitation, not a bug. `custom:role` therefore never reaches the policy engine, so the role-gated `permit` never fires.',
      source: {
        file: GATEWAY_README,
        quote: 'never reaches the policy engine, so the role-gated `permit` never fires.',
      },
    },
    {
      id: 'gateway-iam-scope',
      title: 'Tighten the gateway-resource IAM scope for multi-gateway accounts.',
      text: 'This sample deploys a single gateway, so the wildcard effectively resolves to it. If your account runs multiple gateways in the region, restrict the statement to the specific gateway ARN after the first deploy, or use a two-phase deploy (create the gateway, then update the policy with its exact ARN).',
      source: {
        file: GATEWAY_README,
        heading: GATEWAY_HARDENING,
        quote: 'Tighten the gateway-resource IAM scope for multi-gateway accounts.',
      },
    },
    {
      id: 'gateway-config-profiles',
      title: 'Env-based config profiles',
      text: '`ENFORCE` + no `exceptionLevel` for prod (`DEBUG` returns verbose denial reasons, useful only for a demo).',
      source: {
        file: GATEWAY_README,
        heading: GATEWAY_HARDENING,
        quote: '`ENFORCE` + no `exceptionLevel` for prod',
      },
    },
    {
      id: 'gateway-pre-token-lambda',
      title: 'Cognito pre-token-generation Lambda',
      text: 'A Cognito pre-token-generation Lambda to surface `custom:role` in the access token, so the role-based Cedar policies fire (today `role`/`email` live only in the ID token, which the gateway does not validate).',
      source: {
        file: GATEWAY_README,
        heading: GATEWAY_HARDENING,
        quote: 'A Cognito **pre-token-generation Lambda** to surface `custom:role` in the',
      },
    },
    {
      id: 'gateway-log-retention',
      title: 'Per-Lambda log retention',
      text: 'Per-Lambda log retention.',
      source: {
        file: GATEWAY_README,
        heading: GATEWAY_HARDENING,
        quote: 'Per-Lambda **log retention**.',
      },
    },
  ],

  blueprint: [
    {
      id: 'blueprint-substitutions',
      text: 'Any substituted LLM Gateway, Tool Gateway, runtime, memory, identity, registry, policy, delivery, observability, or safety implementation until its full contract matrix passes.',
      source: {
        file: BLUEPRINT_README,
        heading: BLUEPRINT_OUTSIDE,
        quote: 'Any substituted LLM Gateway, Tool Gateway, runtime, memory, identity, registry, policy',
      },
    },
    {
      id: 'blueprint-scale-benchmark',
      text: 'A demonstrated rollout to hundreds of engineers or a measured fleet-capacity benchmark.',
      source: {
        file: BLUEPRINT_README,
        heading: BLUEPRINT_OUTSIDE,
        quote: 'A demonstrated rollout to hundreds of engineers or a measured fleet-capacity benchmark.',
      },
    },
    {
      id: 'blueprint-regions',
      text: 'Any Region other than `eu-west-1` until independently validated.',
      source: {
        file: BLUEPRINT_README,
        heading: BLUEPRINT_OUTSIDE,
        quote: 'Any Region other than `eu-west-1` until independently validated.',
      },
    },
    {
      id: 'blueprint-legacy-paths',
      text: 'Legacy direct-Bedrock evaluation, online-evaluation, ECS LiteLLM, and direct circuit-breaker paths that rely on cross-Region profiles.',
      source: {
        file: BLUEPRINT_README,
        heading: BLUEPRINT_OUTSIDE,
        quote: 'Legacy direct-Bedrock evaluation, online-evaluation, ECS LiteLLM',
      },
    },
    {
      id: 'blueprint-vpc-lattice',
      text: 'VPC Lattice private endpoints.',
      source: {
        file: BLUEPRINT_README,
        heading: BLUEPRINT_OUTSIDE,
        quote: 'VPC Lattice private endpoints.',
      },
    },
    {
      id: 'blueprint-transaction-search',
      text: 'Transaction Search enabled by default.',
      source: {
        file: BLUEPRINT_README,
        heading: BLUEPRINT_OUTSIDE,
        quote: 'Transaction Search enabled by default.',
      },
    },
    {
      id: 'blueprint-rate-limiting',
      text: 'Native Gateway rate limiting as a hard quota or authorization control.',
      source: {
        file: BLUEPRINT_README,
        heading: BLUEPRINT_OUTSIDE,
        quote: 'Native Gateway rate limiting as a hard quota or authorization control.',
      },
    },
    {
      id: 'blueprint-cedar-wrapper',
      text: 'Automatic retirement of the Lambda Cedar wrapper.',
      source: {
        file: BLUEPRINT_README,
        heading: BLUEPRINT_OUTSIDE,
        quote: 'Automatic retirement of the Lambda Cedar wrapper.',
      },
    },
    {
      id: 'blueprint-no-certification',
      text: 'A compliance certification, availability SLA, or guarantee that future AWS changes preserve behavior.',
      source: {
        file: BLUEPRINT_README,
        heading: BLUEPRINT_OUTSIDE,
        quote: 'A compliance certification, availability SLA, or guarantee that future AWS changes preserve behavior.',
      },
    },
    {
      id: 'blueprint-runtime-network-mode',
      title: 'Runtime network posture',
      text: 'Network posture: `networkMode = PUBLIC`, matching the live commit.',
      source: {
        file: 'enterprise-agentic-ai-platform-blueprint/apps/workload-account/lib/d03-workstream-runtime-memory-stack.ts',
        quote: 'Network posture: `networkMode = PUBLIC`, matching the live commit.',
      },
    },
    {
      id: 'blueprint-evaluation-gate-scaffold',
      title: 'Evaluation gate',
      text: 'This is a scaffolded implementation',
      source: {
        file: 'enterprise-agentic-ai-platform-blueprint/scripts/evaluation_gate.py',
        quote: 'This is a scaffolded implementation',
      },
    },
    {
      id: 'blueprint-do-not-extrapolate',
      title: 'Region support',
      text: 'A Region is supportable only after independent service-availability, model and residency, IAM/SCP, availability-zone, strict synth, positive/adversarial, rollback, observability, and teardown gates pass there. Do not extrapolate from Ireland.',
      source: {
        file: BLUEPRINT_README,
        heading: BLUEPRINT_OUTSIDE,
        quote: 'Do not extrapolate from Ireland.',
      },
    },
    // The Agent Factory Portal (opt-in). Each text is one README bullet under
    // "Outside the current envelope", whole. facts.test.ts fails when the README
    // has a portal bullet that is not here word for word, or the reverse.
    {
      id: 'blueprint-portal-scope',
      title: 'Agent Factory Portal scope',
      text: 'Agent Factory Portal: a production deployment, any Region other than `eu-west-1`, deployment through the Platform or Workload pipeline, and a rollback. The portal stages were validated in one nonproduction environment, deployed by operators through scoped CloudFormation execution roles.',
      source: {
        file: BLUEPRINT_README,
        heading: BLUEPRINT_OUTSIDE,
        quote: 'Agent Factory Portal: a production deployment, any Region other than `eu-west-1`',
      },
    },
    {
      id: 'blueprint-portal-entra-sign-in',
      title: 'Portal sign-in through Microsoft Entra ID',
      text: "Agent Factory Portal sign-in through Microsoft Entra ID. It is implemented and covered by unit and conformance tests, token verification inside the functions included, and by a decision of the blueprint's owner it is not validated live.",
      source: {
        file: BLUEPRINT_README,
        heading: BLUEPRINT_OUTSIDE,
        quote: 'Agent Factory Portal sign-in through Microsoft Entra ID.',
      },
    },
    {
      id: 'blueprint-portal-saml-sign-in',
      title: 'Portal workforce sign-in over SAML',
      text: "Agent Factory Portal workforce sign-in over SAML beyond what was run: any provider other than AWS IAM Identity Center, containment by federated responders, turning the option off again, a person in more than two groups, the limit of 2,048 characters on a person's groups, and group values with spaces or punctuation.",
      source: {
        file: BLUEPRINT_README,
        heading: BLUEPRINT_OUTSIDE,
        quote: 'Agent Factory Portal workforce sign-in over SAML beyond what was run',
      },
    },
    {
      id: 'blueprint-portal-containment-scale',
      title: 'Portal containment at scale',
      text: "Agent Factory Portal containment at scale: a Runtime with thousands of live sessions (the sweeper's reach is calculated, not measured), and two tools changing one Runtime resource policy at the same moment.",
      source: {
        file: BLUEPRINT_README,
        heading: BLUEPRINT_OUTSIDE,
        quote: 'Agent Factory Portal containment at scale: a Runtime with thousands of live sessions',
      },
    },
    {
      id: 'blueprint-portal-request-flooding',
      title: 'Portal request flooding',
      text: "Agent Factory Portal request flooding before the web ACL acts. It needed 18 to 46 seconds in the validation runs, and until then the route budgets are the bound, so one signed-in person who floods the read routes can make other people's reads fail. Several people behind one source address above its limit were not measured, and neither was a rotation of the origin secret on a deployed stack.",
      source: {
        file: BLUEPRINT_README,
        heading: BLUEPRINT_OUTSIDE,
        quote: 'Agent Factory Portal request flooding before the web ACL acts. It needed 18 to 46 seconds in the validation runs',
      },
    },
    {
      id: 'blueprint-portal-shared-accounts',
      title: 'Portal in an account shared by several tenants',
      text: 'Agent Factory Portal in an account that several tenants share. The `tenant-id` tag decides there who reads a Runtime or a Tool Gateway and who may contain a Runtime, so the tag is an authority. The opt-in tenant-tag guard (SCP-14) is not validated live. Its statements were checked in the IAM policy simulator, and a measurement made before the live run found that, as committed, they would refuse a create that carries the tag by a principal without a tenant tag. The run stopped before the guard was attached, and the statements are being corrected: do not attach the guard until the correction and its live run are recorded here.',
      source: {
        file: BLUEPRINT_README,
        heading: BLUEPRINT_OUTSIDE,
        quote: 'Agent Factory Portal in an account that several tenants share.',
      },
    },
    {
      id: 'blueprint-portal-authorities',
      title: 'Portal authorities that IAM cannot narrow',
      text: "Agent Factory Portal authorities that IAM cannot narrow. The permission that writes the containment statement could write any statement on a Runtime's resource policy in a cell that opted in, so the portal's functions, their code and their roles are protected authorities of the Platform account; and the two-person rule is as strong as the identity provider's guarantee of one subject per person.",
      source: {
        file: BLUEPRINT_README,
        heading: BLUEPRINT_OUTSIDE,
        quote: 'Agent Factory Portal authorities that IAM cannot narrow.',
      },
    },
    {
      id: 'blueprint-portal-checks-not-run',
      title: 'Portal checks that were not run',
      text: 'Agent Factory Portal views and options whose live checks were not run, or had nothing to run against, in the validation environment: the read-scope opt-out, the pre-promotion check on a policy engine that only logs, verdicts of effective access per tool against a Tool Gateway whose policies are known in advance, Amazon Inspector\'s read of a container image, a GuardDuty finding on a Runtime\'s role, golden-path adoption for agents that declare a golden path, and the latest pipeline run in "my agents".',
      source: {
        file: BLUEPRINT_README,
        heading: BLUEPRINT_OUTSIDE,
        quote: 'Agent Factory Portal views and options whose live checks were not run, or had nothing to run against',
      },
    },
    {
      id: 'blueprint-portal-scp-11-and-telemetry',
      title: 'Portal with SCP-11, the record step and organization telemetry',
      text: "Agent Factory Portal with SCP-11 attached (the approver role in the protected authority manifest), the agent record step running inside the Workload pipeline, and organization-wide telemetry: the Omni read covers the portal's own account.",
      source: {
        file: BLUEPRINT_README,
        heading: BLUEPRINT_OUTSIDE,
        quote: 'Agent Factory Portal with SCP-11 attached (the approver role in the protected authority manifest)',
      },
    },
    {
      id: 'blueprint-portal-work-in-progress',
      title: 'Portal work in progress',
      text: "Agent Factory Portal work in progress: billed cost by allocation tag, release approval with the evidence beside it, and proposals for a policy mode change or for tool subscriptions as change descriptors. None is described here or validated. A pull request opened by the portal is left out by a decision of the blueprint's owner: the portal holds no repository credential.",
      source: {
        file: BLUEPRINT_README,
        heading: BLUEPRINT_OUTSIDE,
        quote: 'Agent Factory Portal work in progress: billed cost by allocation tag, release approval',
      },
    },
  ],
};

/**
 * What each project states it has validated, verbatim. Only the Blueprint
 * publishes such a list (README section 15, "Live-validated reference
 * envelope", validated in eu-west-1); the other projects have none.
 */
export const validated: Record<ProjectId, Limitation[]> = {
  workshop: [],
  'self-service': [],
  'mcp-gateway': [],
  blueprint: [
    {
      id: 'blueprint-validated-pipelines',
      text: 'Platform and Workload pipelines through production.',
      source: { file: BLUEPRINT_README, heading: BLUEPRINT_VALIDATED, quote: 'Platform and Workload pipelines through production.' },
    },
    {
      id: 'blueprint-validated-registry',
      text: 'AWS Agent Registry record resolution and governance.',
      source: { file: BLUEPRINT_README, heading: BLUEPRINT_VALIDATED, quote: 'AWS Agent Registry record resolution and governance.' },
    },
    {
      id: 'blueprint-validated-generated-agents',
      text: 'Generated agents using LiteLLMModel and MCPClient.',
      source: { file: BLUEPRINT_README, heading: BLUEPRINT_VALIDATED, quote: 'Generated agents using `LiteLLMModel` and `MCPClient`.' },
    },
    {
      id: 'blueprint-validated-agentcore',
      text: 'AgentCore Identity, Runtime, Memory, Inference Gateway, and Tool Gateway.',
      source: { file: BLUEPRINT_README, heading: BLUEPRINT_VALIDATED, quote: 'AgentCore Identity, Runtime, Memory, Inference Gateway, and Tool Gateway.' },
    },
    {
      id: 'blueprint-validated-guardrail',
      text: 'Benign and adversarial Guardrail calls with exact admitted and blocked outcomes.',
      source: { file: BLUEPRINT_README, heading: BLUEPRINT_VALIDATED, quote: 'Benign and adversarial Guardrail calls with exact admitted and blocked outcomes.' },
    },
    {
      id: 'blueprint-validated-http-429',
      text: 'Exact HTTP 429 behavior for an unallocated model.',
      source: { file: BLUEPRINT_README, heading: BLUEPRINT_VALIDATED, quote: 'Exact HTTP 429 behavior for an unallocated model.' },
    },
    {
      id: 'blueprint-validated-cross-account-denial',
      text: 'Direct cross-account Runtime denial.',
      source: { file: BLUEPRINT_README, heading: BLUEPRINT_VALIDATED, quote: 'Direct cross-account Runtime denial.' },
    },
    {
      id: 'blueprint-validated-runtime-update',
      text: 'Runtime update cancellation, rollback, and re-run while sampled sessions remained available.',
      source: { file: BLUEPRINT_README, heading: BLUEPRINT_VALIDATED, quote: 'Runtime update cancellation, rollback, and re-run while sampled sessions remained available.' },
    },
    {
      id: 'blueprint-validated-evaluation-gates',
      text: 'Evaluation gates for regression, quality, tool success, refusal, latency, and cost.',
      source: { file: BLUEPRINT_README, heading: BLUEPRINT_VALIDATED, quote: 'Evaluation gates for regression, quality, tool success, refusal, latency, and cost.' },
    },
    {
      id: 'blueprint-validated-management-queries',
      text: 'Management queries across linked Platform and Workstream logs and metrics.',
      source: { file: BLUEPRINT_README, heading: BLUEPRINT_VALIDATED, quote: 'Management queries across linked Platform and Workstream logs and metrics.' },
    },
    {
      id: 'blueprint-validated-otel-correlation',
      text: 'Gateway application-log and OTEL span correlation after regional propagation.',
      source: { file: BLUEPRINT_README, heading: BLUEPRINT_VALIDATED, quote: 'Gateway application-log and OTEL span correlation after regional propagation.' },
    },
    {
      id: 'blueprint-validated-teardown',
      text: 'Dependency-ordered teardown and direct zero-residual inventories across all three account roles.',
      source: { file: BLUEPRINT_README, heading: BLUEPRINT_VALIDATED, quote: 'Dependency-ordered teardown and direct zero-residual inventories across all three account roles.' },
    },
  ],
};

/** Limitations for one project. */
export function getLimitations(projectId: ProjectId): Limitation[] {
  return limitations[projectId];
}
