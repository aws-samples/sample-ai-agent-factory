/*
 * Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
 * SPDX-License-Identifier: MIT-0
 */
import { Aws, Duration, RemovalPolicy, Stack } from "aws-cdk-lib";
import {
  CfnRoute,
  CfnStage,
  HttpApi,
  HttpMethod,
  HttpRoute,
  IHttpRouteAuthorizer,
} from "aws-cdk-lib/aws-apigatewayv2";
import { ITable } from "aws-cdk-lib/aws-dynamodb";
import { HttpLambdaAuthorizer, HttpLambdaResponseType } from "aws-cdk-lib/aws-apigatewayv2-authorizers";
import { HttpLambdaIntegration } from "aws-cdk-lib/aws-apigatewayv2-integrations";
import {
  Effect,
  ManagedPolicy,
  PolicyStatement,
  Role,
  ServicePrincipal,
} from "aws-cdk-lib/aws-iam";
import { IKey } from "aws-cdk-lib/aws-kms";
import {
  Architecture,
  Code,
  Function as LambdaFunction,
  Runtime,
  Tracing,
} from "aws-cdk-lib/aws-lambda";
import { LogGroup, RetentionDays } from "aws-cdk-lib/aws-logs";
import { ISecret } from "aws-cdk-lib/aws-secretsmanager";
import { NagSuppressions } from "cdk-nag";
import { Construct } from "constructs";
import {
  PortalEnvironment,
  PortalIdentityProvider,
  PortalReadScope,
  PortalRole,
  portalApiRoleName,
  portalContainmentTargetRoleName,
  portalFleetReaderRoleName,
  portalSweepTargetRoleName,
} from "./naming";
import { PORTAL_ORIGIN_VERIFY_HEADER } from "./portal-origin-secret-construct";

/** One Workstream cell the portal reads. */
/** A request budget for one route: sustained requests per second, and the burst above it. */
export interface PortalRouteThrottle {
  readonly rateLimit: number;
  readonly burstLimit: number;
}

/** The liveness route, which needs no token. */
export const PORTAL_HEALTH_ROUTE_THROTTLE: PortalRouteThrottle = { rateLimit: 5, burstLimit: 10 };

/** The budget every route without one of its own shares (the reads). */
export const PORTAL_DEFAULT_ROUTE_THROTTLE: PortalRouteThrottle = { rateLimit: 25, burstLimit: 50 };

/**
 * The profile route (`GET /api/v1/users/me`), where a person is given their
 * caller key. A request for it carries no caller key yet, so the edge web
 * ACL counts it per source address only. The budget is the route's own, so
 * a flood of profile reads does not take the budget the other reads share,
 * and it is above what the web ACL lets one address send (a synthesis check
 * in `assertPortalApiRateLimits`), so one address cannot use it up once the
 * web ACL has begun to block.
 */
export const PORTAL_PROFILE_ROUTE_THROTTLE: PortalRouteThrottle = { rateLimit: 30, burstLimit: 60 };

/** Route key of the liveness route, as the authorizer function compares it. */
export const PORTAL_HEALTH_ROUTE_KEY = "GET /api/v1/health";

/**
 * Route key of the profile route, as the authorizer function compares it
 * (`PORTAL_SESSION_ROUTE_KEY` in its environment). On this route, and on no
 * other, the authorizer asks for the origin secret and the token and for no
 * caller key, and hands the person's caller key to the read function.
 */
export const PORTAL_SESSION_ROUTE_KEY = "GET /api/v1/users/me";

/**
 * The header in which a caller presents its caller key, and the header the
 * edge web ACL counts a person's requests on.
 *
 * The caller key is a keyed hash of the token's subject, made by the
 * authorizer function from a generation of the origin secret: 43 characters
 * that do not contain the subject. A person is given their own key by the
 * profile route, and it cannot be worked out without the origin secret, so,
 * unlike a subject id, it is not something another signed-in person knows.
 * On every route but the liveness route and the profile route the
 * authorizer refuses a request whose header is not, byte for byte, the key
 * of the token's subject.
 *
 * The web ACL cannot check the header, so a key is worth protecting: this
 * stack writes it to no log, and the edge web ACL stores a hash in its
 * place.
 */
export const PORTAL_CALLER_HEADER = "x-portal-caller";

/**
 * How long API Gateway reuses an authorizer answer for the same header values.
 *
 * Measured on a throwaway stack: API Gateway reuses every answer under the
 * identity-source values, an allow, a refusal (401 or 403) and a failure
 * (500) alike, and it kept a failure until the end of the TTL. So the TTL is
 * how long a wrong answer stays. 60 seconds is chosen because:
 *   - the answers that can be wrong are the failures: the authorizer function
 *     throttled or timed out, or started without being able to read what it
 *     needs. Such a 500 stays on one token (for the liveness route, on
 *     everyone) for at most a minute. At the 300 seconds first proposed it
 *     would lock a signed-in person out for five;
 *   - a cached allow is not a risk at any length: each function verifies the
 *     token again and decides the role itself, so an expired or revoked token
 *     is refused there whatever the gateway cached;
 *   - the cost is one authorizer invocation per signed-in person per minute
 *     (one more in a minute in which that person's profile is read, which
 *     has an authorizer of its own), which is small next to that person's
 *     requests. A flood of distinct header values costs one invocation per
 *     value at any setting;
 *   - no caching at all would invoke the authorizer for every request: its
 *     concurrency would bound all traffic, and a flood that repeats one set
 *     of headers would cost an invocation each time instead of one a minute.
 * It also equals the edge web ACL's counting window, so "wait a minute" holds
 * for both.
 */
export const PORTAL_AUTHORIZER_RESULT_TTL_SECONDS = 60;

/**
 * Timeout of the authorizer function, in seconds.
 *
 * A timeout is a failure, and API Gateway keeps a failure for the result TTL.
 * The function's longest request is one more pass over the origin secrets
 * and one fetch of the issuer's signing keys, 6.5 seconds by its own time
 * limits (a conformance test reads them from the function's source). The
 * timeout must be above that and below the 10 seconds API Gateway waits for
 * an authorizer (a fixed quota of HTTP APIs).
 */
export const PORTAL_AUTHORIZER_TIMEOUT_SECONDS = 8;

/**
 * Reserved concurrency of the authorizer function: its guaranteed share of
 * the account's concurrency, and the most a flood of distinct header values
 * can take from the other functions of the account.
 *
 * A throttled authorizer is a failure API Gateway keeps for the result TTL,
 * where a throttled function behind a route only fails that one request. So
 * the authorizer is given more room than the read function (20): when many
 * people arrive at once it is the functions that turn requests away for a
 * moment, not the authorizer that pins an error on a person for a minute.
 * Once its execution environments are warm an answer needs no call to
 * another service (the secrets and the keys are held), so a few of them
 * serve many distinct callers; the limit matters while they start, because
 * each reads the secrets and the keys first.
 * The value is a judgement, not a measurement: what a person without a
 * cached answer gets while a flood of distinct header values holds every
 * execution environment has not been measured.
 */
export const PORTAL_AUTHORIZER_RESERVED_CONCURRENCY = 50;

/** Identity sources of the authorizer of every data route. A request missing one is answered 401 by API Gateway. */
export const PORTAL_CALLER_IDENTITY_SOURCES: readonly string[] = [
  `$request.header.${PORTAL_ORIGIN_VERIFY_HEADER}`,
  "$request.header.Authorization",
  `$request.header.${PORTAL_CALLER_HEADER}`,
];

/**
 * Identity sources of the authorizer of the profile route: the origin secret
 * and the token. No caller key: this is the route that hands it out.
 */
export const PORTAL_SESSION_IDENTITY_SOURCES: readonly string[] = [
  `$request.header.${PORTAL_ORIGIN_VERIFY_HEADER}`,
  "$request.header.Authorization",
];

/** Identity source of the authorizer of the liveness route. */
export const PORTAL_ORIGIN_IDENTITY_SOURCES: readonly string[] = [`$request.header.${PORTAL_ORIGIN_VERIFY_HEADER}`];

/**
 * Gives routes a request budget of their own.
 *
 * The stage's default budget is shared by every route that has no setting of
 * its own (measured: a flood of reads by one signed-in user also throttled an
 * action route). A route named here is counted separately, so traffic on the
 * other routes cannot use up its budget.
 */
export function throttlePortalRoute(httpApi: HttpApi, routes: HttpRoute[], throttle: PortalRouteThrottle): void {
  const stage = httpApi.defaultStage?.node.defaultChild as CfnStage;
  const settings = { ...((stage.routeSettings as Record<string, unknown> | undefined) ?? {}) };
  for (const route of routes) {
    const resource = route.node.defaultChild as CfnRoute;
    settings[resource.routeKey] = {
      ThrottlingRateLimit: throttle.rateLimit,
      ThrottlingBurstLimit: throttle.burstLimit,
      DetailedMetricsEnabled: true,
    };
    // A stage cannot name a route that does not exist yet.
    stage.addDependency(resource);
  }
  stage.routeSettings = settings;
}

export interface PortalCell {
  readonly tenantId: string;
  readonly agentId: string;
  readonly applicationId?: string;
  readonly environment: PortalEnvironment;
  readonly accountId: string;
  readonly region: string;
  /**
   * External id configured on the cell's fleet reader role. The role is named
   * for the portal's environment, whatever the cell's own environment is.
   */
  readonly externalId: string;
  /** Prefix of the CloudWatch alarms that belong to the cell. */
  readonly alarmNamePrefix?: string;
  /** Workload pipeline (in the Platform account) that releases the cell. */
  readonly pipelineName?: string;
  /** Name shown instead of the account id. */
  readonly accountAlias?: string;
  /** The cell has deployed the containment target role (agent-factory-portal-containment stage). */
  readonly containment?: boolean;
  /**
   * The cell deployed that role with the spans option (`agenticai/portalContainmentSpans=true`),
   * so containment may also look for session ids in the cell's spans. Needs `containment`.
   */
  readonly containmentSpans?: boolean;
  /** URL of the cell's CloudWatch Omni domain, for "Open in Omni". */
  readonly omniDomainUrl?: string;
  /** Region of the cell's Omni space. */
  readonly omniRegion?: string;
  /**
   * The cell deployed its fleet reader with the posture reads
   * (`agenticai/portalPostureReads=true` on the fleet reader stage), so the
   * portal may read the security services of the cell's account. Without it
   * the portal asks the cell for none of them and shows "not granted".
   */
  readonly posture?: boolean;
  /**
   * The cell deployed its fleet reader with the data-access reads
   * (`agenticai/portalDataAccessReads=true` on the fleet reader stage), so
   * the portal may read the policies of a Runtime's role and the settings and
   * tags of the stores they name.
   */
  readonly dataAccess?: boolean;
  /**
   * The cell's account deployed the cost reader role (the
   * `agent-factory-portal-cost-reader` stage), so the portal's scheduled cost
   * collector may read the account's cost and its budgets. The role is one
   * per account: an account has it once one of its cells says so. Used only
   * while the portal's cost feature is on.
   */
  readonly cost?: boolean;
  /**
   * The cell's account deployed its fleet reader with the proposal checks
   * (`agenticai/portalProposalChecks=true` on the fleet reader stage), so the
   * portal's two proposal functions may assume that reader to check a
   * proposed change against what the cell runs. The reader is one role of an
   * account: an account has it once one of its cells says so. Used only
   * while change proposals are on. Without it the two functions are handed
   * no role for the account, ask it for nothing, and refuse a proposal that
   * needs such a check with the reason.
   */
  readonly proposalChecks?: boolean;
}

/** What {@link portalCellsEnvironment} leaves out unless it is asked for. */
export interface PortalCellsEnvironmentOptions {
  /**
   * Also say which optional reads each cell granted on its fleet reader
   * (`posture`, `dataAccess`). Only the read function assumes that role, so
   * only its PORTAL_CELLS carries them: the action functions are not told,
   * and their configuration does not change when a cell grants a read.
   */
  readonly readGrants?: boolean;
  /**
   * Also say which cells are in an account that deployed the cost reader
   * role (`cost: true`). Only the read function is told, and only while the
   * cost feature is on. It assumes nothing in a cell for cost: it reads the
   * snapshot, and uses the flag to say which accounts have no cost reader.
   * The role's ARN goes to the cost collector alone
   * (`portalCostCellsEnvironment`).
   */
  readonly costGrants?: boolean;
  /**
   * Also say which cells are in an account whose fleet reader trusts the two
   * proposal functions (`proposalChecks: true`). Only those two functions and
   * the read function are told, and only while change proposals are on: the
   * two functions to know which readers they may assume, the read function
   * to say where a proposal can be checked.
   */
  readonly proposalGrants?: boolean;
}

/**
 * The accounts whose fleet reader trusts the two proposal functions: every
 * account for which a cell says `proposalChecks`. The reader is one role of
 * an account, so one cell speaks for every cell of its account. In order.
 */
export function portalProposalCheckAccountIds(cells: readonly PortalCell[]): string[] {
  return [...new Set(cells.filter((cell) => cell.proposalChecks).map((cell) => cell.accountId))].sort();
}

/**
 * The accounts that deployed the cost reader role: every account for which a
 * cell says `cost`. The role is one per account (IAM roles and billing are
 * not regional), so one cell speaks for every cell of its account. In order.
 */
export function portalCostAccountIds(cells: readonly PortalCell[]): string[] {
  return [...new Set(cells.filter((cell) => cell.cost).map((cell) => cell.accountId))].sort();
}

/** Cell configuration as the portal functions read it (PORTAL_CELLS). */
export function portalCellsEnvironment(
  cells: readonly PortalCell[],
  environment: PortalEnvironment,
  partition: string,
  options: PortalCellsEnvironmentOptions = {},
): Record<string, unknown>[] {
  const costAccounts = new Set(options.costGrants ? portalCostAccountIds(cells) : []);
  const proposalAccounts = new Set(options.proposalGrants ? portalProposalCheckAccountIds(cells) : []);
  return cells.map((c) => ({
    tenantId: c.tenantId,
    agentId: c.agentId,
    applicationId: c.applicationId,
    environment: c.environment,
    accountId: c.accountId,
    accountAlias: c.accountAlias,
    region: c.region,
    readerRoleArn: `arn:${partition}:iam::${c.accountId}:role/${portalFleetReaderRoleName(environment)}`,
    externalId: c.externalId,
    alarmNamePrefix: c.alarmNamePrefix,
    pipelineName: c.pipelineName,
    containmentRoleArn: c.containment
      ? `arn:${partition}:iam::${c.accountId}:role/${portalContainmentTargetRoleName(environment)}`
      : undefined,
    // The sweeper function's own role in the cell: no resource policy write and no tag read.
    sweepRoleArn: c.containment
      ? `arn:${partition}:iam::${c.accountId}:role/${portalSweepTargetRoleName(environment)}`
      : undefined,
    containmentSpans: c.containment && c.containmentSpans ? true : undefined,
    omniDomainUrl: c.omniDomainUrl,
    omniRegion: c.omniRegion,
    // A grant is written only as `true`, never as `false`: an absent flag is
    // what the read function takes as "not granted".
    posture: options.readGrants && c.posture ? true : undefined,
    dataAccess: options.readGrants && c.dataAccess ? true : undefined,
    // The account's cost reader, as a flag and never as a role: whoever is told this assumes
    // nothing with it. Written for every cell of an account that has the role.
    cost: costAccounts.has(c.accountId) ? true : undefined,
    // The account's fleet reader trusts the two proposal functions. A flag, as above: written
    // for every cell of such an account, and only for the functions that are told.
    proposalChecks: proposalAccounts.has(c.accountId) ? true : undefined,
  }));
}

/**
 * The partition of the snapshot table that holds billed cost, as a
 * leading-key pattern: one item per account (`COST#ACCOUNT#<account id>`)
 * and one for the last run (`COST#RUN`). The cost collector writes under it
 * and the read API reads under it; the table holds nothing else.
 */
export const PORTAL_COST_SNAPSHOT_KEYS: readonly string[] = ["COST#*"];

/**
 * What the read API does with the cost snapshot: it reads it. It cannot
 * write an item, so nothing a request does changes what the collector
 * stored, and it holds no AWS Cost Explorer or AWS Budgets action, so no
 * request can cause a billed call.
 */
export const PORTAL_API_COST_SNAPSHOT_ACTIONS: readonly string[] = ["dynamodb:Query"];

/**
 * A tag key, as the read function accepts one for a data store's
 * classification (`_TAG_KEY` in the API's `portal_api/config.py`; keep the
 * two alike). Narrower than what AWS accepts: it begins with a letter or a
 * digit.
 */
export const PORTAL_TAG_KEY_PATTERN = /^[A-Za-z0-9][A-Za-z0-9 _.:/=+@-]{0,127}$/;

/** The key the read function uses when the deployment names none. */
export const PORTAL_DATA_CLASSIFICATION_TAG_DEFAULT = "data-classification";

/**
 * Refuses, at synthesis, a classification tag key the read function would
 * refuse when it starts: it answers every request with a configuration error
 * then, so a key that only fails there deploys cleanly and leaves a portal
 * nobody can use. `aws:` begins the keys AWS reserves, in any spelling. White
 * space around the key is refused here, where the function would drop it, so
 * that the deployed value is the key that is looked for.
 */
export function assertPortalDataClassificationTag(tagKey: string): void {
  if (
    typeof tagKey !== "string" ||
    !PORTAL_TAG_KEY_PATTERN.test(tagKey) ||
    tagKey !== tagKey.trim() ||
    tagKey.toLowerCase().startsWith("aws:")
  ) {
    throw new Error(
      `Portal API: '${String(tagKey)}' is not a tag key for the data classification. ` +
        "Use 1 to 128 letters, digits, spaces and _ . : / = + @ -, beginning with a letter or a digit and not with aws:.",
    );
  }
}

/** Read-only Registry actions of the portal API in the Platform account. */
export const PORTAL_API_REGISTRY_ACTIONS: readonly string[] = [
  "agent-registry:ListRegistryRecords",
  "agent-registry:GetRegistryRecord",
];

/**
 * Read-only release-evidence actions on the named Workload pipelines.
 *
 * `ListActionExecutions` also returns when each action execution started,
 * which for a manual approval that waits is the time it began to wait. AWS
 * CodePipeline authorizes the action against the pipeline (Service
 * Authorization Reference, read 2026-11-30), so the statement that holds it
 * for the release evidence covers a read of that time as well, on exactly
 * the pipelines the cells name, and no further grant is needed for it.
 */
export const PORTAL_API_PIPELINE_ACTIONS: readonly string[] = [
  "codepipeline:ListPipelineExecutions",
  "codepipeline:ListActionExecutions",
];

/**
 * The two more reads of those pipelines the read API holds while release
 * approval is on.
 *
 * The state of a pipeline's stages says whether a production approval waits
 * and for which execution. It does not say since when: measured live on
 * 2026-11-30, the state holds no time of the last status change for a manual
 * approval that still waits. The action executions hold that time (see
 * {@link PORTAL_API_PIPELINE_ACTIONS}).
 *
 * The answer to `GetPipelineState` also holds the token of an approval that
 * waits. The token is not a credential: AWS CodePipeline asks for it together
 * with `codepipeline:PutApprovalResult` on the approval action, which the
 * read role never holds, and the read function hands the token to nobody.
 *
 * The declaration of a pipeline (`GetPipeline`) says whether the pipeline
 * takes its production approval only with a release receipt: a Workload
 * pipeline with the managed runtime canary, whose action `CanaryDeploy` of
 * the stage `Prod` is handed the id of the execution in the environment
 * variable `CANARY_PIPELINE_EXECUTION_ID`. Neither the state of a pipeline
 * nor the action executions say that. The read function asks for the
 * declaration only while a production approval waits, and offers no approval
 * of such a pipeline (REL-05). The answer holds more than that one fact: the
 * pipeline's service role, its artifact store and the settings of every
 * action, the plain environment variables of a build action among them. The
 * read function keeps the one fact and hands nothing of the rest to anybody.
 * AWS CodePipeline authorizes the action against the pipeline (Service
 * Authorization Reference, read 2026-12-04), so it is held on exactly the
 * pipelines the cells name.
 *
 * Both reads are granted only with the opt-in: without release approval the
 * read role is what it was, holds no action that returns a token, and reads
 * no declaration.
 */
export const PORTAL_API_RELEASE_STATE_ACTIONS: readonly string[] = [
  "codepipeline:GetPipelineState",
  "codepipeline:GetPipeline",
];

/**
 * A pipeline name as AWS CodePipeline accepts one, which is also what the
 * portal's functions accept (`_PIPELINE_NAME` in the API's
 * `portal_api/config.py`; keep the two alike).
 */
export const PORTAL_PIPELINE_NAME_PATTERN = /^[A-Za-z0-9.@_-]{1,100}$/;

/**
 * Refuses, at synthesis, a cell's pipeline name that could not be one. The
 * name is written into the ARN of an IAM statement, where `*` and `?` are
 * wildcards: a cell whose pipeline were named `*` would hand the read role
 * the executions of every pipeline of the account and, with release
 * approval, the release approval function the production approval of every
 * one of them. The portal's functions refuse such a name when they start, so
 * a name that only fails there deploys cleanly and leaves a portal that
 * answers every request with a configuration error.
 */
export function assertPortalPipelineName(name: string, what: string): void {
  if (typeof name !== "string" || !PORTAL_PIPELINE_NAME_PATTERN.test(name)) {
    throw new Error(
      `${what}: '${String(name)}' is not a pipeline name. ` +
        "Use the name of one AWS CodePipeline pipeline: 1 to 100 letters, digits and . @ _ - and no wildcard.",
    );
  }
}

/** The pipelines the cells name, each once, in order, and each checked ({@link assertPortalPipelineName}). */
export function portalPipelineNames(cells: readonly PortalCell[]): string[] {
  const names = [...new Set(cells.map((cell) => cell.pipelineName).filter((name): name is string => !!name))].sort();
  for (const name of names) {
    const cell = cells.find((candidate) => candidate.pipelineName === name)!;
    assertPortalPipelineName(name, `Portal API: cell ${cell.tenantId}/${cell.agentId} pipelineName`);
  }
  return names;
}

/**
 * What a function is told while an opt-in of the governed actions is on: the
 * variable holds this word, and is absent otherwise. An absent variable is
 * how the read function knows that a feature is off, and says so instead of
 * offering an action no route serves.
 */
export const PORTAL_FEATURE_ON = "true";
/** Read function: release approval is on (the release approval function and its routes exist). */
export const PORTAL_RELEASE_APPROVAL_VARIABLE = "PORTAL_RELEASE_APPROVAL";
/** Read function: change proposals are on (the proposal functions and their routes exist). */
export const PORTAL_CHANGE_PROPOSALS_VARIABLE = "PORTAL_CHANGE_PROPOSALS";

/** Read-only Guardrail catalogue actions. */
export const PORTAL_API_GUARDRAIL_ACTIONS: readonly string[] = [
  "bedrock:ListGuardrails",
  "bedrock:GetGuardrail",
  "bedrock:ListTagsForResource",
];

/**
 * The three AWS Organizations reads with which the read API reports whether
 * the tenant-tag guard (SCP-14 of the `management` stage) is attached to an
 * account that several tenants share: the account's parents, the service
 * control policies attached to the account and to each parent, and the
 * content of those policies. Granted only when the cells hold such an account.
 */
export const PORTAL_API_ORGANIZATIONS_ACTIONS: readonly string[] = [
  "organizations:ListParents",
  "organizations:ListPoliciesForTarget",
  "organizations:DescribePolicy",
];

/** An account and Region in which the cells of more than one tenant are configured. */
export interface PortalSharedAccount {
  readonly accountId: string;
  readonly region: string;
  /** The tenants configured there, in order. Always more than one. */
  readonly tenants: readonly string[];
}

/**
 * Where the built portal API carries the statements of the tenant-tag guard
 * (SCP-14), relative to the bundle. Its build copies them from
 * `packages/organizations/src/scps/scp-14-tenant-tag-guard.statements.json`,
 * and the read function looks for them there when it reports whether an
 * account that several tenants share is guarded. A bundle without the file
 * reports every such account as unknown.
 */
export const PORTAL_API_GUARD_STATEMENTS_FILE = "guard/tenant-tag-guard.json";

/**
 * The accounts and Regions that several tenants share: every account and
 * Region for which the cells name more than one tenant. There the account
 * does not say whose a Runtime is, and the portal takes the tenant from the
 * Runtime's `tenant-id` tag. The same rule as the portal's functions apply to
 * `PORTAL_CELLS` (`tenant_for` in the API's `portal_api/authorities.py`).
 * Ordered by account, then Region.
 */
export function portalSharedAccounts(cells: readonly PortalCell[]): PortalSharedAccount[] {
  const tenantsByPlace = new Map<string, { accountId: string; region: string; tenants: Set<string> }>();
  for (const cell of cells) {
    const place = `${cell.accountId}/${cell.region}`;
    const entry = tenantsByPlace.get(place) ?? { accountId: cell.accountId, region: cell.region, tenants: new Set() };
    entry.tenants.add(cell.tenantId);
    tenantsByPlace.set(place, entry);
  }
  return [...tenantsByPlace.values()]
    .filter((entry) => entry.tenants.size > 1)
    .map((entry) => ({ accountId: entry.accountId, region: entry.region, tenants: [...entry.tenants].sort() }))
    .sort((a, b) => a.accountId.localeCompare(b.accountId) || a.region.localeCompare(b.region));
}

export interface PortalApiProps {
  readonly environment: PortalEnvironment;
  /** Directory holding the built API bundle (handler.py at its root). */
  readonly codePath: string;
  readonly identityProvider: PortalIdentityProvider;
  /** OIDC issuer of the tokens the authorizer function and each API function verify. */
  readonly jwtIssuer: string;
  /** Accepted token audiences. */
  readonly jwtAudience: readonly string[];
  /** Where the issuer publishes its signing keys, when that does not follow from the issuer (Entra). */
  readonly jwksUrl?: string;
  /** Group to portal role, with a group named as in `groupTenantMap`. */
  readonly groupRoleMap: Readonly<Record<string, PortalRole>>;
  readonly registryId: string;
  readonly registryArn: string;
  /**
   * Registry holding agent governance records, when it is not the Platform
   * Registry (see PortalAgentRegistry). The read API then reads agent records
   * there and tool records from the Platform Registry.
   */
  readonly agentRegistry?: { readonly id: string; readonly arn: string };
  /**
   * Organization-scoped discovery Registry (PortalDiscoveryRegistry). When
   * set, the inventory also shows what AWS Agent Registry detects.
   */
  readonly discoveryRegistry?: { readonly id: string; readonly arn: string };
  /** Owner groups that exist in the identity source; others are flagged ownerless. */
  readonly ownerGroups?: readonly string[];
  /** Days without an invocation after which an agent is flagged inactive. */
  readonly inactiveDays?: number;
  /** Optional minimum interval in milliseconds between GetRegistryRecord attempts in one reader. */
  readonly registryGetIntervalMs?: number;
  readonly registryCacheTable?: ITable;
  readonly cells: readonly PortalCell[];
  /**
   * Browser origins the functions accept (`PORTAL_ALLOWED_ORIGINS`). The web
   * application calls the API on its own origin, through the distribution, so
   * the HTTP API itself has no CORS configuration.
   */
  readonly allowedOrigins: readonly string[];
  /**
   * Every generation of the origin secret the authorizer accepts, in the
   * order of `PortalOriginSecrets.accepted`: the generation after the one
   * CloudFront sends, the one after that, the one CloudFront sends, the one
   * before. The authorizer function may read these and no other secret. It
   * is handed their ARNs in this order and makes each person's caller key
   * with the first one it has read, so the order decides which generation
   * new keys are made with. The function's settings loader refuses a list
   * longer than it is built for (`MAX_ORIGIN_SECRETS` in the API's
   * `portal_api/config.py`); a conformance test holds that limit against
   * the four generations the portal stack hands over.
   */
  readonly originSecrets: readonly ISecret[];
  /** Approved model catalogue shown by the portal. */
  readonly modelAllowlist?: readonly {
    readonly modelId: string;
    readonly provider: string;
    readonly regions: readonly string[];
    readonly status: string;
  }[];
  /** Tag that marks the Platform's Guardrail profiles. */
  readonly guardrailTag?: { readonly key: string; readonly value: string };
  readonly logRetention?: RetentionDays;
  /**
   * Operator-provisioned customer managed key for the portal's log groups.
   * Its key policy must already allow CloudWatch Logs of this Region. The
   * stack never creates or changes a key (same custody rule as the Omni hub).
   */
  readonly logsKey?: IKey;
  /**
   * Registration audit trail. When set, the read API may query it (never
   * write it).
   */
  readonly auditTable?: ITable;
  /**
   * Group to tenant ids. The read API scopes what a person reads by it (see
   * `readScope`), and `/users/me` tells the web application which tenants
   * the user may register for. The action functions enforce it themselves.
   * A group is named by the value the identity provider puts into the token:
   * the name of a user pool group, an app role or group object id with
   * Microsoft Entra ID, and the id of a group, not its name, with AWS IAM
   * Identity Center over SAML.
   */
  readonly groupTenantMap?: Readonly<Record<string, readonly string[]>>;
  /**
   * What a signed-in person reads: `tenant` (the default) or `fleet`. Handed
   * to the function as `PORTAL_READ_SCOPE`, always, so the deployed setting
   * is never an absent variable.
   */
  readonly readScope?: PortalReadScope;
  /**
   * Key of the tag that carries a data store's classification, for the
   * data-access view (`PORTAL_DATA_CLASSIFICATION_TAG`). The read function
   * uses `data-classification` when none is given, so the variable is set
   * only for another key.
   */
  readonly dataClassificationTag?: string;
  /**
   * The snapshot of billed cost the cost collector writes (`PortalCost.table`),
   * when the cost feature is on. The read API may then query it, under the
   * cost partition only, and is told its name (`PORTAL_COST_TABLE`) and which
   * cells are in an account with a cost reader. It never writes the table and
   * never calls AWS Cost Explorer or AWS Budgets: its role holds neither.
   * Without it the read function has no such variable, and says that cost is
   * not switched on.
   */
  readonly costTable?: ITable;
  /**
   * Release approval is on (`PortalActions.releaseApproval`). The read
   * function is told (`PORTAL_RELEASE_APPROVAL`), so that it shows a waiting
   * production approval, and offers a decision on it, only where a function
   * can take one. Its role gains two reads of the pipelines the cells name,
   * their state and their declaration
   * ({@link PORTAL_API_RELEASE_STATE_ACTIONS}), and no write.
   */
  readonly releaseApproval?: boolean;
  /**
   * Change proposals are on (`PortalActions.changeProposals`). The read
   * function is told (`PORTAL_CHANGE_PROPOSALS`), so that it offers a
   * proposal only where a function can record one, and which cells let a
   * proposal be checked (`proposalChecks` in `PORTAL_CELLS`). Its role gains
   * nothing: it reads the proposals from the audit trail it already reads.
   */
  readonly changeProposals?: boolean;
}

/**
 * The portal's read-only API: one function behind an Amazon API Gateway HTTP
 * API. The function reads the Platform Registry with its own role and reads
 * each cell by assuming that cell's fleet reader role.
 *
 * The API is an origin of the portal's CloudFront distribution and is meant
 * to be called only through it. An HTTP API has no web ACL and no resource
 * policy, so the one check that runs before a route is a Lambda authorizer:
 * the authorizer function refuses a request that does not carry the origin
 * secret CloudFront adds, verifies the token, and refuses a request whose
 * `x-portal-caller` header is not the caller key of the token's subject.
 * Measured: a request it refuses, and one API Gateway refuses for a missing
 * header, does not use up a route budget.
 *
 * One function stands behind three authorizers, and which check it makes
 * follows from the route key of the request:
 *
 *   PortalOrigin   the liveness route             origin secret
 *   PortalSession  the profile route              origin secret, token
 *   PortalCaller   every other route              origin secret, token, caller key
 *
 * They are three authorizers and not three modes of one because API Gateway
 * reuses a kept answer on every route of the same authorizer: an answer
 * given without a token, or without a caller key, must never open a route
 * that asks for one.
 *
 * The profile route is where a person is given their caller key. The
 * authorizer puts it into the context of that route's request
 * (`callerKey`), and the read function passes it on in its answer; no
 * other route's context holds it, and the access log does not record it.
 *
 * The functions behind the routes do not rely on the authorizer: each
 * verifies the token again and takes nobody's role from the invocation
 * event.
 */
export class PortalApi extends Construct {
  readonly role: Role;
  readonly handler: LambdaFunction;
  readonly httpApi: HttpApi;
  /** The authorizer every data route uses (origin secret, token, caller key). */
  readonly authorizer: IHttpRouteAuthorizer;
  /** The authorizer function behind the three authorizers. */
  readonly authorizerFunction: LambdaFunction;
  /**
   * The API's own endpoint, ending in `/api/v1`. It is an origin: the web
   * application and every other client call `<portal URL>/api/v1`.
   */
  readonly originBaseUrl: string;
  /** Host name of the API's own endpoint, for the distribution's origin. */
  readonly originDomainName: string;

  constructor(scope: Construct, id: string, props: PortalApiProps) {
    super(scope, id);
    const stack = Stack.of(this);
    const registryInterval = props.registryGetIntervalMs ?? 0;
    if (!Number.isInteger(registryInterval) || registryInterval < 0 || registryInterval > 1000) {
      throw new Error("Portal API: registryGetIntervalMs must be a whole number between 0 and 1000.");
    }
    if (props.allowedOrigins.length === 0) {
      throw new Error("Portal API: at least one allowed origin is required.");
    }
    if (props.jwtAudience.length === 0) {
      throw new Error("Portal API: at least one JWT audience is required.");
    }
    if (props.originSecrets.length === 0) {
      throw new Error("Portal API: at least one origin secret is required.");
    }
    for (const cell of props.cells) {
      if (!/^\d{12}$/.test(cell.accountId)) {
        throw new Error(`Portal API: cell ${cell.tenantId}/${cell.agentId} accountId must be 12 digits.`);
      }
      // Written into the ARN of an IAM statement below, so it must be a name and not a pattern.
      if (cell.pipelineName) {
        assertPortalPipelineName(cell.pipelineName, `Portal API: cell ${cell.tenantId}/${cell.agentId} pipelineName`);
      }
    }
    if (props.dataClassificationTag !== undefined) assertPortalDataClassificationTag(props.dataClassificationTag);

    const handlerLogs = new LogGroup(this, "HandlerLogs", {
      retention: props.logRetention ?? RetentionDays.ONE_YEAR,
      removalPolicy: RemovalPolicy.DESTROY,
      encryptionKey: props.logsKey,
    });
    const accessLogs = new LogGroup(this, "AccessLogs", {
      retention: props.logRetention ?? RetentionDays.ONE_YEAR,
      removalPolicy: RemovalPolicy.DESTROY,
      encryptionKey: props.logsKey,
    });

    this.role = new Role(this, "Role", {
      roleName: portalApiRoleName(props.environment),
      description:
        "Agent Factory Portal API. Read-only: Platform Registry, release evidence, Guardrail catalogue, and the fleet reader role of each Workstream cell.",
      assumedBy: new ServicePrincipal("lambda.amazonaws.com"),
    });
    const policy = new ManagedPolicy(this, "ReadOnly", {
      description: "Agent Factory Portal API: read-only platform data plus its own log and trace writes.",
      roles: [this.role],
    });
    if (props.registryCacheTable) {
      policy.addStatements(new PolicyStatement({
        sid: "ReadRegistryDescriptorCache",
        actions: ["dynamodb:BatchGetItem"],
        resources: [props.registryCacheTable.tableArn],
      }));
    }
    policy.addStatements(
      new PolicyStatement({
        sid: "PortalWriteOwnLogs",
        effect: Effect.ALLOW,
        actions: ["logs:CreateLogStream", "logs:PutLogEvents"],
        resources: [handlerLogs.logGroupArn, `${handlerLogs.logGroupArn}:*`],
      }),
    );
    policy.addStatements(
      new PolicyStatement({
        sid: "PortalTracing",
        effect: Effect.ALLOW,
        actions: ["xray:PutTraceSegments", "xray:PutTelemetryRecords"],
        resources: ["*"],
      }),
    );
    policy.addStatements(
      new PolicyStatement({
        sid: "PortalReadRegistry",
        effect: Effect.ALLOW,
        actions: [...PORTAL_API_REGISTRY_ACTIONS],
        resources: [
          props.registryArn,
          `${props.registryArn}/record/*`,
          ...(props.agentRegistry
            ? [props.agentRegistry.arn, `${props.agentRegistry.arn}/record/*`]
            : []),
          ...(props.discoveryRegistry
            ? [props.discoveryRegistry.arn, `${props.discoveryRegistry.arn}/record/*`]
            : []),
        ],
      }),
    );
    policy.addStatements(
      new PolicyStatement({
        sid: "PortalListGuardrails",
        effect: Effect.ALLOW,
        actions: ["bedrock:ListGuardrails"],
        resources: ["*"],
        conditions: { StringEquals: { "aws:RequestedRegion": stack.region } },
      }),
    );
    policy.addStatements(
      new PolicyStatement({
        sid: "PortalReadGuardrails",
        effect: Effect.ALLOW,
        actions: ["bedrock:GetGuardrail", "bedrock:ListTagsForResource"],
        resources: [
          `arn:${Aws.PARTITION}:bedrock:${stack.region}:${stack.account}:guardrail/*`,
        ],
      }),
    );
    if (props.auditTable) {
      policy.addStatements(
        new PolicyStatement({
          sid: "PortalReadAuditTrail",
          effect: Effect.ALLOW,
          actions: ["dynamodb:Query"],
          resources: [props.auditTable.tableArn],
        }),
      );
    }
    if (props.costTable) {
      // Billed cost is served from what the scheduled collector stored. The
      // role reads that one table, under the cost partition, and holds no
      // AWS Cost Explorer or AWS Budgets action: a flood of requests reads
      // DynamoDB and can never cause a billed Cost Explorer call.
      policy.addStatements(
        new PolicyStatement({
          sid: "PortalReadCostSnapshot",
          effect: Effect.ALLOW,
          actions: [...PORTAL_API_COST_SNAPSHOT_ACTIONS],
          resources: [props.costTable.tableArn],
          conditions: { "ForAllValues:StringLike": { "dynamodb:LeadingKeys": [...PORTAL_COST_SNAPSHOT_KEYS] } },
        }),
      );
    }
    const pipelineNames = [
      ...new Set(props.cells.map((c) => c.pipelineName).filter((n): n is string => !!n)),
    ];
    if (pipelineNames.length > 0) {
      policy.addStatements(
        new PolicyStatement({
          sid: "PortalReadReleaseEvidence",
          effect: Effect.ALLOW,
          actions: [...PORTAL_API_PIPELINE_ACTIONS],
          resources: pipelineNames.map(
            (name) =>
              `arn:${Aws.PARTITION}:codepipeline:${stack.region}:${stack.account}:${name}`,
          ),
        }),
      );
      if (props.releaseApproval) {
        // With release approval: whether a production approval waits, and whether the pipeline
        // takes it only with a release receipt. A statement of its own, so that the statement
        // above is what it was, with or without the opt-in.
        policy.addStatements(
          new PolicyStatement({
            sid: "PortalReadReleaseApprovalState",
            effect: Effect.ALLOW,
            actions: [...PORTAL_API_RELEASE_STATE_ACTIONS],
            resources: pipelineNames.map(
              (name) =>
                `arn:${Aws.PARTITION}:codepipeline:${stack.region}:${stack.account}:${name}`,
            ),
          }),
        );
      }
    }
    const readerRoleArns = [
      ...new Set(
        props.cells.map(
          (c) =>
            `arn:${Aws.PARTITION}:iam::${c.accountId}:role/${portalFleetReaderRoleName(props.environment)}`,
        ),
      ),
    ];
    if (readerRoleArns.length > 0) {
      policy.addStatements(
        new PolicyStatement({
          sid: "PortalAssumeFleetReader",
          effect: Effect.ALLOW,
          actions: ["sts:AssumeRole"],
          resources: readerRoleArns,
        }),
      );
    }

    // The read function is the one that assumes a cell's fleet reader, so it is the one that is
    // told which optional reads the cell granted on that role. With the cost feature on it is
    // also told which cells are in an account with a cost reader, as a flag: the role there is
    // the collector's to assume, not this function's.
    const cellsEnv = portalCellsEnvironment(props.cells, props.environment, Aws.PARTITION, {
      readGrants: true,
      costGrants: props.costTable !== undefined,
      proposalGrants: props.changeProposals === true,
    });

    // Omni Context Graph of the portal's own account (the space's READ access
    // grant for this role is created by operators). Other accounts' spaces
    // are not reachable: an Omni space is read from its own account only.
    const omniRegions = [
      ...new Set(
        props.cells
          .filter((c) => c.accountId === stack.account && c.omniRegion)
          .map((c) => c.omniRegion as string),
      ),
    ];
    if (omniRegions.length > 0) {
      policy.addStatements(
        new PolicyStatement({
          sid: "PortalReadOmniContextGraph",
          effect: Effect.ALLOW,
          actions: ["cloudwatch:GetContextGraph"],
          resources: ["*"],
          conditions: { StringEquals: { "aws:RequestedRegion": omniRegions } },
        }),
      );
    }

    // The tenant-tag guard of an account several tenants share: whether the
    // guard's statements are in a service control policy on the account or
    // on one of its parents. Three AWS Organizations reads, granted only when
    // the cells hold such an account, and reported only: who may contain an
    // agent does not depend on the answer.
    //
    // AWS Organizations serves these reads to the management account and to
    // a member account that is a delegated administrator for an AWS service
    // (documented), and to no other account whatever this statement says. A
    // portal whose account is neither reports the guard as unknown.
    //
    // The resources are named by type, not `*`. An Organizations ARN carries
    // the management account id and the organization id, which this stack
    // does not know, so those two parts are wildcards: the shared accounts by
    // id, any organizational unit and root (the parents of an account are
    // not known at synthesis), and any service control policy of the
    // organization. The role cannot list what is attached to another account
    // or read a policy of another type. An AWS managed policy (FullAWSAccess)
    // has no organization in its ARN and is not readable: the reader skips
    // the policies the list marks as AWS managed.
    const sharedAccountIds = [...new Set(portalSharedAccounts(props.cells).map((shared) => shared.accountId))];
    if (sharedAccountIds.length > 0) {
      const organization = `arn:${Aws.PARTITION}:organizations::*`;
      policy.addStatements(
        new PolicyStatement({
          sid: "PortalReadOrganizationPolicies",
          effect: Effect.ALLOW,
          actions: [...PORTAL_API_ORGANIZATIONS_ACTIONS],
          resources: [
            ...sharedAccountIds.map((accountId) => `${organization}:account/o-*/${accountId}`),
            `${organization}:ou/o-*/ou-*`,
            `${organization}:root/o-*/r-*`,
            `${organization}:policy/o-*/service_control_policy/p-*`,
          ],
        }),
      );
    }

    // The function must not start before its permissions exist.
    this.handler = new LambdaFunction(this, "Handler", {
      description: "Agent Factory Portal read-only API.",
      runtime: Runtime.PYTHON_3_13,
      architecture: Architecture.ARM_64,
      handler: "handler.handler",
      code: Code.fromAsset(props.codePath),
      // Permissions come only from the managed policy above; the function
      // construct must not add an inline policy to the role.
      role: this.role.withoutPolicyUpdates(),
      memorySize: 1024,
      timeout: Duration.seconds(29),
      reservedConcurrentExecutions: 20,
      tracing: Tracing.ACTIVE,
      logGroup: handlerLogs,
      environment: {
        PORTAL_ENV: props.environment,
        PORTAL_REGISTRY_ID: props.registryId,
        PORTAL_REGISTRY_REGION: stack.region,
        ...(props.agentRegistry ? { PORTAL_AGENT_REGISTRY_ID: props.agentRegistry.id } : {}),
        ...(props.discoveryRegistry ? { PORTAL_DISCOVERY_REGISTRY_ID: props.discoveryRegistry.id } : {}),
        ...(props.ownerGroups ? { PORTAL_OWNER_GROUPS: JSON.stringify(props.ownerGroups) } : {}),
        ...(props.inactiveDays ? { PORTAL_INACTIVE_DAYS: String(props.inactiveDays) } : {}),
        ...(registryInterval ? { PORTAL_REGISTRY_GET_INTERVAL_MS: String(registryInterval) } : {}),
        ...(props.registryCacheTable ? { PORTAL_REGISTRY_CACHE_TABLE: props.registryCacheTable.tableName } : {}),
        PORTAL_CELLS: stack.toJsonString(cellsEnv),
        PORTAL_IDENTITY_PROVIDER: props.identityProvider,
        // The function verifies the caller's token itself, as the action functions do: no
        // function takes a person's role from the invocation event.
        PORTAL_JWT_ISSUER: props.jwtIssuer,
        PORTAL_JWT_AUDIENCE: stack.toJsonString(props.jwtAudience),
        ...(props.jwksUrl ? { PORTAL_JWKS_URL: props.jwksUrl } : {}),
        PORTAL_GROUP_ROLE_MAP: JSON.stringify(props.groupRoleMap),
        PORTAL_GUARDRAIL_TAG_KEY: props.guardrailTag?.key ?? "",
        PORTAL_GUARDRAIL_TAG_VALUE: props.guardrailTag?.value ?? "",
        PORTAL_MODEL_ALLOWLIST: JSON.stringify(
          (props.modelAllowlist ?? []).map((m) => ({
            model_id: m.modelId,
            provider: m.provider,
            regions: m.regions,
            status: m.status,
          })),
        ),
        PORTAL_ALLOWED_ORIGINS: stack.toJsonString(props.allowedOrigins),
        PORTAL_CACHE_TTL_SECONDS: "30",
        ...(props.auditTable ? { PORTAL_AUDIT_TABLE: props.auditTable.tableName } : {}),
        ...(props.groupTenantMap
          ? { PORTAL_GROUP_TENANT_MAP: JSON.stringify(props.groupTenantMap) }
          : {}),
        PORTAL_READ_SCOPE: props.readScope ?? "tenant",
        ...(props.dataClassificationTag !== undefined
          ? { PORTAL_DATA_CLASSIFICATION_TAG: props.dataClassificationTag }
          : {}),
        // Only with the cost feature: an absent variable is how the function knows it is off.
        ...(props.costTable ? { PORTAL_COST_TABLE: props.costTable.tableName } : {}),
        // Only with release approval: absent, the function says that no decision can be taken here.
        ...(props.releaseApproval ? { [PORTAL_RELEASE_APPROVAL_VARIABLE]: PORTAL_FEATURE_ON } : {}),
        // Only with change proposals: absent, the function says that nothing can be proposed here.
        ...(props.changeProposals ? { [PORTAL_CHANGE_PROPOSALS_VARIABLE]: PORTAL_FEATURE_ON } : {}),
      },
    });

    this.httpApi = new HttpApi(this, "HttpApi", {
      apiName: `agenticai-portal-${props.environment}`,
      description: "Agent Factory Portal read-only API.",
      createDefaultStage: true,
      // No CORS configuration: the web application calls the API on its own
      // origin, through the distribution. A CORS configuration would also make
      // the API depend on the distribution, which now depends on the API.
    });
    const integration = new HttpLambdaIntegration("PortalIntegration", this.handler);

    // The authorizer function. Its role name is generated (it falls under the
    // execution policy's stack-name prefix) and its policy holds its own log
    // and trace writes and the read of the origin secrets, nothing else.
    const authorizerLogs = new LogGroup(this, "AuthorizerLogs", {
      retention: props.logRetention ?? RetentionDays.ONE_YEAR,
      removalPolicy: RemovalPolicy.DESTROY,
      encryptionKey: props.logsKey,
    });
    const authorizerRole = new Role(this, "AuthorizerRole", {
      description:
        "Agent Factory Portal API authorizer. Reads the origin secret generations; holds no other authority.",
      assumedBy: new ServicePrincipal("lambda.amazonaws.com"),
    });
    const authorizerPolicy = new ManagedPolicy(this, "AuthorizerPolicy", {
      description: "Agent Factory Portal API authorizer: the origin secret generations plus its own log and trace writes.",
      roles: [authorizerRole],
      statements: [
        new PolicyStatement({
          sid: "AuthorizerWriteOwnLogs",
          effect: Effect.ALLOW,
          actions: ["logs:CreateLogStream", "logs:PutLogEvents"],
          resources: [authorizerLogs.logGroupArn, `${authorizerLogs.logGroupArn}:*`],
        }),
        new PolicyStatement({
          sid: "AuthorizerTracing",
          effect: Effect.ALLOW,
          actions: ["xray:PutTraceSegments", "xray:PutTelemetryRecords"],
          resources: ["*"],
        }),
        new PolicyStatement({
          sid: "AuthorizerReadOriginSecrets",
          effect: Effect.ALLOW,
          actions: ["secretsmanager:GetSecretValue"],
          resources: props.originSecrets.map((secret) => secret.secretArn),
        }),
      ],
    });
    this.authorizerFunction = new LambdaFunction(this, "AuthorizerFunction", {
      description: "Agent Factory Portal API authorizer: origin secret, token and caller key.",
      runtime: Runtime.PYTHON_3_13,
      architecture: Architecture.ARM_64,
      handler: "authorizer_handler.handler",
      code: Code.fromAsset(props.codePath),
      role: authorizerRole.withoutPolicyUpdates(),
      memorySize: 512,
      timeout: Duration.seconds(PORTAL_AUTHORIZER_TIMEOUT_SECONDS),
      reservedConcurrentExecutions: PORTAL_AUTHORIZER_RESERVED_CONCURRENCY,
      tracing: Tracing.ACTIVE,
      logGroup: authorizerLogs,
      // What the function's settings loader reads, and nothing else: the same
      // token settings as the functions behind it, where the origin secrets
      // are, which route needs no token, and which route hands out the
      // caller key.
      environment: {
        PORTAL_IDENTITY_PROVIDER: props.identityProvider,
        PORTAL_JWT_ISSUER: props.jwtIssuer,
        PORTAL_JWT_AUDIENCE: stack.toJsonString(props.jwtAudience),
        ...(props.jwksUrl ? { PORTAL_JWKS_URL: props.jwksUrl } : {}),
        // ARNs only. The values are read at start and never stand in the
        // template or in the function's configuration. In the order given
        // (`PortalOriginSecrets.accepted`, which is not by age): the
        // function makes caller keys with the first generation it has read
        // and accepts a key made with any of them.
        PORTAL_ORIGIN_SECRET_ARNS: stack.toJsonString(props.originSecrets.map((secret) => secret.secretArn)),
        PORTAL_HEALTH_ROUTE_KEY,
        // The function's own default is this same key. It is handed over all
        // the same, so that the key the function compares is the key of the
        // route this stack makes, whatever either side's default becomes.
        PORTAL_SESSION_ROUTE_KEY,
      },
    });
    this.authorizerFunction.node.addDependency(authorizerPolicy);

    const cache = Duration.seconds(PORTAL_AUTHORIZER_RESULT_TTL_SECONDS);
    const authorizer = (this.authorizer = new HttpLambdaAuthorizer("PortalCaller", this.authorizerFunction, {
      authorizerName: "PortalCaller",
      identitySource: [...PORTAL_CALLER_IDENTITY_SOURCES],
      // Simple responses ({"isAuthorized": ...}), which come with payload format 2.0.
      responseTypes: [HttpLambdaResponseType.SIMPLE],
      resultsCacheTtl: cache,
    }));
    // The liveness route needs no token, so its authorizer names the origin
    // secret alone. It is a second authorizer, not a second mode of the first:
    // API Gateway reuses a cached answer on every route of the same
    // authorizer, and an answer given for the liveness route must never open
    // a data route.
    const originAuthorizer = new HttpLambdaAuthorizer("PortalOrigin", this.authorizerFunction, {
      authorizerName: "PortalOrigin",
      identitySource: [...PORTAL_ORIGIN_IDENTITY_SOURCES],
      // Simple responses ({"isAuthorized": ...}), which come with payload format 2.0.
      responseTypes: [HttpLambdaResponseType.SIMPLE],
      resultsCacheTtl: cache,
    });
    // The profile route needs the token and no caller key, because it is
    // where a person is given the key. A third authorizer for the same
    // reason as the second: an answer kept under the origin secret and the
    // token alone must never open a route that also asks for the caller key.
    const sessionAuthorizer = new HttpLambdaAuthorizer("PortalSession", this.authorizerFunction, {
      authorizerName: "PortalSession",
      identitySource: [...PORTAL_SESSION_IDENTITY_SOURCES],
      // Simple responses ({"isAuthorized": ...}), which come with payload format 2.0.
      responseTypes: [HttpLambdaResponseType.SIMPLE],
      resultsCacheTtl: cache,
    });
    // The read API serves GET only; any other method has no route unless the
    // governed actions add their own routes to their own functions.
    this.httpApi.addRoutes({
      path: "/api/v1/{proxy+}",
      methods: [HttpMethod.GET],
      integration,
      authorizer,
    });
    const healthRoutes = this.httpApi.addRoutes({
      path: "/api/v1/health",
      methods: [HttpMethod.GET],
      integration,
      authorizer: originAuthorizer,
    });
    // A route of its own for the profile read, served by the same function
    // as every other read. Documented: API Gateway picks the route that
    // matches a request in full before the greedy one, so this route, with
    // its authorizer and its budget, is the one that answers the path. The
    // path is the one in the route key the authorizer function is told.
    const sessionRoutes = this.httpApi.addRoutes({
      path: PORTAL_SESSION_ROUTE_KEY.slice(PORTAL_SESSION_ROUTE_KEY.indexOf(" ") + 1),
      methods: [HttpMethod.GET],
      integration,
      authorizer: sessionAuthorizer,
    });

    const stage = this.httpApi.defaultStage?.node.defaultChild as CfnStage;
    stage.accessLogSettings = {
      destinationArn: accessLogs.logGroupArn,
      format: JSON.stringify({
        requestId: "$context.requestId",
        requestTime: "$context.requestTime",
        routeKey: "$context.routeKey",
        status: "$context.status",
        sourceIp: "$context.identity.sourceIp",
        // What the authorizer function verified ("-" on the liveness route).
        // The subject and nothing else of the authorizer's context: on the
        // profile route that context also holds the person's caller key,
        // which is written to no log.
        subject: "$context.authorizer.subject",
        authorizerError: "$context.authorizer.error",
        integrationError: "$context.integrationErrorMessage",
        responseLength: "$context.responseLength",
      }),
    };
    stage.defaultRouteSettings = {
      throttlingBurstLimit: PORTAL_DEFAULT_ROUTE_THROTTLE.burstLimit,
      throttlingRateLimit: PORTAL_DEFAULT_ROUTE_THROTTLE.rateLimit,
      detailedMetricsEnabled: true,
    };
    // The one route that reaches the function without a token gets a small budget of its own.
    throttlePortalRoute(this.httpApi, healthRoutes, PORTAL_HEALTH_ROUTE_THROTTLE);
    // The profile route is not under the web ACL's limit per person (a
    // request for it has no caller key yet), so it does not draw on the
    // budget the other reads share: a flood of it leaves them served.
    throttlePortalRoute(this.httpApi, sessionRoutes, PORTAL_PROFILE_ROUTE_THROTTLE);
    accessLogs.grantWrite(new ServicePrincipal("apigateway.amazonaws.com"));

    this.originBaseUrl = `${this.httpApi.apiEndpoint}/api/v1`;
    // The default stage serves at the root, so the paths the distribution
    // forwards (`/api/v1/...`) are the route paths as they are.
    this.originDomainName = `${this.httpApi.apiId}.execute-api.${stack.region}.${stack.urlSuffix}`;

    this.handler.node.addDependency(policy);
    NagSuppressions.addResourceSuppressions(
      policy,
      [
        {
          id: "AwsSolutions-IAM5",
          reason:
            "SEC-039: X-Ray segment writes have no resource type; Registry records and Guardrail profiles are created by the Platform pipeline after synthesis, so reads are scoped to the one Registry's records and to this account's Guardrails; log writes are scoped to the function's own log group streams. The policy holds no mutating action other than the function's own log and trace writes." +
            (sharedAccountIds.length > 0
              ? " SEC-055: the three AWS Organizations reads name each shared account by id, and organizational units, roots and service control policies by type; the management account id and the organization id in those ARNs are not known to this stack, and an account's parents are not known at synthesis."
              : ""),
        },
      ],
      true,
    );
    NagSuppressions.addResourceSuppressions(
      authorizerPolicy,
      [
        {
          id: "AwsSolutions-IAM5",
          reason:
            "SEC-039: X-Ray segment writes have no resource type; log writes are scoped to the function's own log group streams. The secret read names each origin secret generation and no pattern.",
        },
      ],
      true,
    );
    NagSuppressions.addResourceSuppressions(
      [this.handler, this.authorizerFunction],
      [
        {
          id: "AwsSolutions-L1",
          reason:
            "SEC-045: Python 3.13 is the runtime the blueprint's functions are built and tested on; the portal bundle is built for it.",
        },
        {
          id: "NIST.800.53.R5-LambdaDLQ",
          reason:
            "SEC-008: the function is invoked synchronously by API Gateway only; a dead-letter queue applies to asynchronous invocation and would never receive an event.",
        },
        {
          id: "NIST.800.53.R5-LambdaInsideVPC",
          reason:
            "SEC-009: the functions call AWS service endpoints (Registry, AgentCore, CloudWatch, CodePipeline, STS, Secrets Manager) and the identity provider's public signing keys, and reach no VPC resource.",
        },
      ],
      true,
    );
    if (!props.logsKey) {
      NagSuppressions.addResourceSuppressions(
        [handlerLogs, accessLogs, authorizerLogs],
        [
          {
            id: "NIST.800.53.R5-CloudWatchLogGroupEncrypted",
            reason:
              "SEC-046: CloudWatch Logs encrypts log data at rest by default. A customer managed key is supplied by operators through agenticai/portalLogsKeyArn; the portal stack does not create or tag keys, so its execution role needs no key administration.",
          },
        ],
        true,
      );
    }
  }
}
