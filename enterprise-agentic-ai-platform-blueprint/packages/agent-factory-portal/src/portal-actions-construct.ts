/*
 * Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
 * SPDX-License-Identifier: MIT-0
 */
import { Aws, Duration, RemovalPolicy, Stack } from "aws-cdk-lib";
import { HttpApi, HttpMethod, IHttpRouteAuthorizer } from "aws-cdk-lib/aws-apigatewayv2";
import { HttpLambdaIntegration } from "aws-cdk-lib/aws-apigatewayv2-integrations";
import { Alarm, ComparisonOperator, TreatMissingData } from "aws-cdk-lib/aws-cloudwatch";
import { SnsAction } from "aws-cdk-lib/aws-cloudwatch-actions";
import { AttributeType, BillingMode, Table, TableEncryption } from "aws-cdk-lib/aws-dynamodb";
import { AnyPrincipal, Effect, ManagedPolicy, PolicyStatement, Role, ServicePrincipal } from "aws-cdk-lib/aws-iam";
import { IKey } from "aws-cdk-lib/aws-kms";
import { Architecture, Code, Function as LambdaFunction, Runtime, Tracing } from "aws-cdk-lib/aws-lambda";
import { SqsEventSource } from "aws-cdk-lib/aws-lambda-event-sources";
import { LogGroup, RetentionDays } from "aws-cdk-lib/aws-logs";
import { Topic } from "aws-cdk-lib/aws-sns";
import { Queue, QueueEncryption } from "aws-cdk-lib/aws-sqs";
import { NagSuppressions } from "cdk-nag";
import { Construct } from "constructs";
import {
  PortalEnvironment,
  PortalRole,
  portalChangeApproverRoleName,
  portalContainmentRoleName,
  portalContainmentTargetRoleName,
  portalFleetReaderRoleName,
  portalProposerRoleName,
  portalReleaseApproverRoleName,
  portalSweeperRoleName,
  portalSweepTargetRoleName,
} from "./naming";
import {
  PORTAL_DEFAULT_ROUTE_THROTTLE,
  PortalCell,
  PortalRouteThrottle,
  portalCellsEnvironment,
  portalPipelineNames,
  portalProposalCheckAccountIds,
  throttlePortalRoute,
} from "./portal-api-construct";

/**
 * Registry actions of the registrar function. It can create, change, submit
 * and delete records; it cannot decide a record's approval status.
 */
export const PORTAL_REGISTRAR_REGISTRY_ACTIONS: readonly string[] = [
  "agent-registry:CreateRegistryRecord",
  "agent-registry:UpdateRegistryRecord",
  "agent-registry:SubmitRegistryRecordForApproval",
  "agent-registry:DeleteRegistryRecord",
  "agent-registry:GetRegistryRecord",
  "agent-registry:ListRegistryRecords",
];

/**
 * Registry actions of the approver function. It can decide a record's status
 * and read the record; it cannot create or change one.
 */
export const PORTAL_APPROVER_REGISTRY_ACTIONS: readonly string[] = [
  "agent-registry:UpdateRegistryRecordStatus",
  "agent-registry:GetRegistryRecord",
];

/**
 * The audit trail is append-only. The registrar only appends; the approver
 * appends and reads (it must find a record's submitter to refuse a
 * self-approval); the read API only reads. Nothing can rewrite or delete.
 */
export const PORTAL_REGISTRAR_AUDIT_ACTIONS: readonly string[] = ["dynamodb:PutItem"];
export const PORTAL_APPROVER_AUDIT_ACTIONS: readonly string[] = ["dynamodb:PutItem", "dynamodb:Query"];
/**
 * The partitions of the audit table each function may touch, as leading-key
 * patterns. The history of a registration is under `RECORD#...`, the review
 * attestations under `REVIEWS`, and the containment history of a Runtime under
 * `CONTAINMENT#<Runtime ARN>`. A function cannot write an entry of another
 * kind: the registrar cannot attest a review, and neither registration
 * function can write into a containment history or the reverse.
 */
export const PORTAL_REGISTRAR_AUDIT_KEYS: readonly string[] = ["RECORD#*"];
export const PORTAL_APPROVER_AUDIT_KEYS: readonly string[] = ["RECORD#*", "REVIEWS"];
export const PORTAL_CONTAINMENT_AUDIT_KEYS: readonly string[] = ["CONTAINMENT#*"];
/**
 * The background sweeper writes under `SWEEP#<Runtime ARN>` only: its one
 * event per sweep and the claim that keeps a sweep from running twice. The
 * events that decide who holds a containment, and so who may release it, are
 * under `CONTAINMENT#<Runtime ARN>`, which the sweeper cannot write. IAM can
 * condition on the partition key and not on the sort key, which is why the
 * sweeper has a partition of its own.
 */
export const PORTAL_SWEEPER_AUDIT_KEYS: readonly string[] = ["SWEEP#*"];
/**
 * A Runtime's history is read from both partitions, by the containment
 * function and by the sweeper. Neither can read a registration's history.
 *
 * The split holds in one direction only. The sweeper cannot write under
 * `CONTAINMENT#`, so it cannot forge who holds a containment. The containment
 * role cannot write under `SWEEP#`, but a sweep event is an item whose
 * `action` attribute says `sweep`, and the readers still take such events
 * from `CONTAINMENT#<Runtime ARN>` (sweeps recorded before the sweeper had a
 * partition of its own lie there). IAM cannot keep the containment role from
 * writing one there: a DynamoDB policy can condition on the partition key
 * (`dynamodb:LeadingKeys`) and on attribute names (`dynamodb:Attributes`),
 * never on the sort key or on an attribute's value, and PutItem replaces a
 * whole item. That role already writes the policy and the events that say who
 * holds a containment, so it gains no authority this way; it could make a
 * scheduled sweep look done.
 */
export const PORTAL_CONTAINMENT_AUDIT_READ_KEYS: readonly string[] = ["CONTAINMENT#*", "SWEEP#*"];
export const PORTAL_SWEEPER_AUDIT_READ_KEYS: readonly string[] = PORTAL_CONTAINMENT_AUDIT_READ_KEYS;
/**
 * The messages of the sweep queue, split between the two functions. Sending
 * starts a sweep: only the containment function does that. Receiving,
 * deleting or hiding a message would make a scheduled sweep disappear: only
 * the sweeper does that. Nobody purges, the two functions included.
 */
export const PORTAL_SWEEP_SEND_ACTIONS: readonly string[] = ["sqs:SendMessage"];
export const PORTAL_SWEEP_TAKE_ACTIONS: readonly string[] = [
  "sqs:ReceiveMessage",
  "sqs:DeleteMessage",
  "sqs:ChangeMessageVisibility",
];
export const PORTAL_SWEEP_PURGE_ACTIONS: readonly string[] = ["sqs:PurgeQueue"];
/**
 * Contain and release are emergency actions: each has a request budget no other route can use up.
 * A route's budget is one bucket for every caller, and a request is counted before the function
 * decides who may act, so the budget is far above what responders need: a refusal costs the
 * function a few milliseconds, and a small budget would let any signed-in user use it up.
 */
export const PORTAL_CONTAINMENT_ROUTE_THROTTLE: PortalRouteThrottle = { rateLimit: 100, burstLimit: 200 };
/** Sweeps run side by side, so one Runtime with very many sessions does not hold up every other. */
export const PORTAL_SWEEPER_CONCURRENCY = 5;
/** A sweep waits at most 15 minutes and runs at most 15; one that is an hour old is not being processed. */
export const PORTAL_SWEEP_BACKLOG_SECONDS = 3600;
/**
 * The containment function reads one record of the agent Registry, to resolve
 * a registered agent's Runtime and tenant. It cannot create, change, submit,
 * approve or delete a record.
 */
export const PORTAL_CONTAINMENT_REGISTRY_ACTIONS: readonly string[] = ["agent-registry:GetRegistryRecord"];
/** What the containment role does with the queue of background sweeps: it sends, and nothing else. */
export const PORTAL_CONTAINMENT_QUEUE_ACTIONS: readonly string[] = ["sqs:SendMessage"];
/**
 * What the sweeper role does with that queue: the three actions an AWS Lambda
 * event source mapping polls a queue with. It cannot send, so it cannot
 * schedule a sweep of its own.
 */
export const PORTAL_SWEEPER_QUEUE_ACTIONS: readonly string[] = [
  "sqs:ReceiveMessage",
  "sqs:DeleteMessage",
  "sqs:GetQueueAttributes",
];
/** A sweep pages through every session of the lookback window; this is the function's own limit. */
export const PORTAL_SWEEPER_TIMEOUT = Duration.seconds(900);
export const PORTAL_AUDIT_READER_ACTIONS: readonly string[] = ["dynamodb:Query"];

/**
 * Release approval (opt-in, `agenticai/portalReleaseApproval=true`).
 *
 * A Workload pipeline stops before production at a manual approval. With
 * this opt-in a function of the portal, with a role of its own, hands the
 * pipeline a person's decision on it. The stage and the two names below are
 * the ones `pipelines/workload-pipeline-stack.ts` gives that approval: stage
 * `Prod`, action `ProdGatewayApproval` (a Workstream with a Tool Gateway) or
 * `ProdApproval` (without one). A pipeline has one of the two.
 *
 * The role can answer those two actions of the pipelines the cells name and
 * no other: not `GatewayPermissionReady` of the same pipeline, not the
 * `SecurityReview` of the Platform pipeline, and no approval of a pipeline
 * no cell names. AWS CodePipeline authorizes `PutApprovalResult` against the
 * action, `<pipeline>/<stage>/<action>` (Service Authorization Reference,
 * read 2026-11-30), so each statement resource is one action of one pipeline.
 */
export const PORTAL_RELEASE_APPROVAL_STAGE = "Prod";
export const PORTAL_RELEASE_APPROVAL_ACTIONS: readonly string[] = ["ProdGatewayApproval", "ProdApproval"];
/** The one write of the release approval function: the answer to a manual approval. */
export const PORTAL_RELEASE_APPROVER_DECISION_ACTIONS: readonly string[] = ["codepipeline:PutApprovalResult"];
/**
 * What the release approval function reads of a pipeline before it answers:
 * the state of its stages (which approval waits, for which execution, and the
 * token AWS CodePipeline asks for with the answer), for an approval the
 * declaration of the pipeline (whether it takes its production approval only
 * with a release receipt, as a Workload pipeline with the managed runtime
 * canary does: the function then takes no approval, REL-05), and the actions
 * of that execution (whether its evaluation gate succeeded). All three are
 * authorized against the pipeline (Service Authorization Reference, read
 * 2026-11-30 and, for `GetPipeline`, 2026-12-04).
 *
 * The declaration also holds the pipeline's service role, its artifact store
 * and the settings of every action. The function reads one fact of it,
 * keeps nothing else, and writes none of it to the audit trail or a log.
 */
export const PORTAL_RELEASE_APPROVER_PIPELINE_READ_ACTIONS: readonly string[] = [
  "codepipeline:GetPipelineState",
  "codepipeline:GetPipeline",
  "codepipeline:ListActionExecutions",
];
/**
 * The release approval function writes a release decision under
 * `RELEASE#...` and nowhere else: it cannot write a registration's history, a
 * containment, a proposal or a decision on one.
 *
 * It reads the decisions on a Workstream's proposals (`PROPOSALS#...`),
 * because the proposer of a change that was approved may not approve the
 * release that carries it: an approval names who proposed. It reads nothing
 * else of the trail. Not its own partition either: every entry it writes is
 * a conditional put, the one it records a refusal once with included, and
 * the read API is what shows a Workstream's release decisions.
 */
export const PORTAL_RELEASE_APPROVER_AUDIT_KEYS: readonly string[] = ["RELEASE#*"];
export const PORTAL_RELEASE_APPROVER_AUDIT_READ_KEYS: readonly string[] = ["PROPOSALS#*"];
/**
 * A release decision is rare and is not an emergency: the approval waits in
 * the pipeline until somebody answers it. Each of the two routes has a
 * budget of its own, which no other route can use up.
 *
 * The budget is the size of the one the reads share, and not smaller. A
 * route's budget is one bucket for every caller, and a request is counted
 * before the function decides who may act. The edge web ACL lets one
 * signed-in person send 5 requests a second and one source address 15, and
 * synthesis holds that source limit below the read budget
 * (`assertPortalApiRateLimits`), so that one address cannot use it all up.
 * A decision route with a smaller budget than that could be used up by one
 * signed-in person of any role, and nobody could decide a release for as
 * long as that person kept sending.
 *
 * What a flood can ask of the function is held by its two execution
 * environments, not by the budget: a refusal costs the function a few
 * milliseconds and no call to another service.
 */
export const PORTAL_RELEASE_ROUTE_THROTTLE: PortalRouteThrottle = PORTAL_DEFAULT_ROUTE_THROTTLE;
export const PORTAL_RELEASE_APPROVER_CONCURRENCY = 2;
/** Entry point of the release approval function in the API bundle, the file the bundle must hold, and its part. */
export const PORTAL_RELEASE_APPROVER_HANDLER = "release_approver_handler.handler";
export const PORTAL_RELEASE_APPROVER_FILE = "release_approver_handler.py";
export const PORTAL_RELEASE_APPROVER_ACTION_ROLE = "release-approver";

/**
 * The production approvals the release approval function may answer: for
 * each pipeline the cells name, the two actions of
 * {@link PORTAL_RELEASE_APPROVAL_ACTIONS} in {@link PORTAL_RELEASE_APPROVAL_STAGE},
 * as `<pipeline>/<stage>/<action>`. Exact names, in order.
 */
export function portalReleaseApprovalTargets(cells: readonly PortalCell[]): string[] {
  return portalPipelineNames(cells).flatMap((pipeline) =>
    PORTAL_RELEASE_APPROVAL_ACTIONS.map((action) => `${pipeline}/${PORTAL_RELEASE_APPROVAL_STAGE}/${action}`),
  );
}

/**
 * Change proposals (opt-in, `agenticai/portalChangeProposals=true`).
 *
 * One person proposes a change to what a Workstream's pipeline deploys (the
 * mode of a Tool Gateway's policy engine, or the tools a Workstream
 * subscribes to), and a second person approves or rejects it. An approval
 * yields a change descriptor: a JSON document that says what to change and
 * where. The portal holds no credential of any repository and changes
 * nothing itself. A descriptor takes effect only when a person has merged
 * it and the Workstream's pipeline has run. Today that pipeline takes both
 * values from CDK context pinned into its Synth step when the pipeline stack
 * is deployed (`agenticai/gatewayPolicyEngineMode`,
 * `agenticai/gaRegistryExpectedToolIds`), so a merged descriptor changes a
 * cell only once an operator has deployed the pipeline with the new values.
 *
 * Two functions with two roles, so that the two-person rule holds in IAM as
 * well as in the functions' rules:
 *
 *   proposer         `proposer_handler.handler`, part `proposer`
 *                    POST /api/v1/proposals
 *                    POST /api/v1/proposals/{proposal_id}/withdraw
 *                    writes under `PROPOSAL-REQUESTS#<tenant>/<agent id>`
 *   change approver  `change_approver_handler.handler`, part `change-approver`
 *                    POST /api/v1/proposals/{proposal_id}/approve
 *                    POST /api/v1/proposals/{proposal_id}/reject
 *                    writes under `PROPOSALS#<tenant>/<agent id>`
 *
 * A decision on a proposal is nothing but an entry of the audit trail, and
 * IAM can condition a write on the partition key only. So what a person
 * proposed and what a second person decided are two partitions: the proposer
 * function cannot write an approval, and the change approver function
 * cannot write a proposal. Both read both partitions (who proposed, and what
 * was decided), and neither can write a registration's history, a
 * containment or a release decision.
 *
 * The decisions are the partition named `PROPOSALS#`, because it is the one
 * release approval reads: the approval of a proposal (`proposal_approve`,
 * which names who proposed) is found there by the release approval function
 * and by the read API. A proposal as it was made, and its withdrawal, are
 * under `PROPOSAL-REQUESTS#`.
 *
 * To check a proposal against what is deployed, both read the tool records
 * of the Platform Registry and assume the fleet reader of an account, where
 * the account deployed its reader with `agenticai/portalProposalChecks=true`
 * and its cells say so in `agenticai/portalCells` (`"proposalChecks": true`).
 * For an account that did not, they are handed no role and ask for nothing.
 * They hold no write in a cell, in a Registry or on a pipeline.
 */
export const PORTAL_PROPOSER_HANDLER = "proposer_handler.handler";
export const PORTAL_PROPOSER_FILE = "proposer_handler.py";
export const PORTAL_PROPOSER_ACTION_ROLE = "proposer";
export const PORTAL_CHANGE_APPROVER_HANDLER = "change_approver_handler.handler";
export const PORTAL_CHANGE_APPROVER_FILE = "change_approver_handler.py";
export const PORTAL_CHANGE_APPROVER_ACTION_ROLE = "change-approver";
/** Where each of the two functions writes, and what both read. */
export const PORTAL_PROPOSER_AUDIT_KEYS: readonly string[] = ["PROPOSAL-REQUESTS#*"];
export const PORTAL_CHANGE_APPROVER_AUDIT_KEYS: readonly string[] = ["PROPOSALS#*"];
export const PORTAL_PROPOSAL_AUDIT_READ_KEYS: readonly string[] = ["PROPOSAL-REQUESTS#*", "PROPOSALS#*"];
/**
 * The two reads of the Platform Registry with which a proposal is checked: a
 * tool that is asked for must be an approved tool record. Neither function
 * can create, change, submit, approve or delete a record, and neither holds
 * an action on the agent Registry. The Platform Registry is the Registry the
 * two functions are told of (`PORTAL_REGISTRY_ID`), as the agent Registry is
 * the one the registration functions are told of.
 */
export const PORTAL_PROPOSAL_REGISTRY_ACTIONS: readonly string[] = [
  "agent-registry:ListRegistryRecords",
  "agent-registry:GetRegistryRecord",
];
/**
 * A proposal and a decision on one are rare and are not emergencies. Each of
 * the four routes has a budget of its own, of the size the release routes
 * have and for the same reason ({@link PORTAL_RELEASE_ROUTE_THROTTLE}), and
 * each function two execution environments.
 */
export const PORTAL_PROPOSAL_ROUTE_THROTTLE: PortalRouteThrottle = PORTAL_DEFAULT_ROUTE_THROTTLE;
export const PORTAL_PROPOSAL_FUNCTION_CONCURRENCY = 2;
/** The routes of the two proposal functions, by the function that serves each. */
export const PORTAL_PROPOSER_ROUTES: readonly string[] = [
  "/api/v1/proposals",
  "/api/v1/proposals/{proposal_id}/withdraw",
];
export const PORTAL_CHANGE_APPROVER_ROUTES: readonly string[] = [
  "/api/v1/proposals/{proposal_id}/approve",
  "/api/v1/proposals/{proposal_id}/reject",
];

export function portalRegistrarRoleName(environment: PortalEnvironment): string {
  return `AgenticAI-RegistryRegistrar-${environment}`;
}

export function portalApproverRoleName(environment: PortalEnvironment): string {
  return `AgenticAI-RegistryApprover-${environment}`;
}

export interface PortalAuditTrailProps {
  readonly environment: PortalEnvironment;
  readonly retain?: boolean;
}

/** Append-only record of every registration decision, allowed or denied. */
export class PortalAuditTrail extends Construct {
  readonly table: Table;

  constructor(scope: Construct, id: string, props: PortalAuditTrailProps) {
    super(scope, id);
    const retain = props.retain ?? props.environment === "prod";
    this.table = new Table(this, "Table", {
      partitionKey: { name: "pk", type: AttributeType.STRING },
      sortKey: { name: "sk", type: AttributeType.STRING },
      billingMode: BillingMode.PAY_PER_REQUEST,
      // Encrypted at rest with an AWS owned key: the stack's execution role
      // then needs no KMS permission (see portal-api-construct on key custody).
      encryption: TableEncryption.DEFAULT,
      pointInTimeRecoverySpecification: { pointInTimeRecoveryEnabled: true },
      deletionProtection: retain,
      removalPolicy: retain ? RemovalPolicy.RETAIN : RemovalPolicy.DESTROY,
    });
    NagSuppressions.addResourceSuppressions(
      this.table,
      [
        {
          id: "NIST.800.53.R5-DynamoDBInBackupPlan",
          reason:
            "SEC-048: the audit trail is protected by point-in-time recovery; enrolling it in an AWS Backup plan is the adopter's organization-wide backup policy, not a stack resource.",
        },
      ],
      true,
    );
  }
}

export interface PortalActionsProps {
  readonly environment: PortalEnvironment;
  /** Directory holding the built API bundle (same bundle as the read API). */
  readonly codePath: string;
  readonly httpApi: HttpApi;
  /**
   * The authorizer of the read API's data routes (`PortalApi.authorizer`):
   * origin secret, token and caller key. Every write route uses it, and
   * never the one of the profile route, which asks for no caller key.
   */
  readonly authorizer: IHttpRouteAuthorizer;
  readonly registryId: string;
  readonly registryArn: string;
  readonly auditTable: Table;
  readonly identityProvider: string;
  /**
   * The issuer and audiences of the sign-in tokens, the same values the API's
   * authorizer function checks. The action functions verify the bearer token
   * themselves with them, so that an event handed to a function directly,
   * with claims of the caller's own making, carries no weight.
   */
  readonly jwtIssuer: string;
  readonly jwtAudience: readonly string[];
  /** Where the issuer publishes its signing keys, when it cannot be derived from the issuer. */
  readonly jwksUrl?: string;
  readonly groupRoleMap: Readonly<Record<string, PortalRole>>;
  /**
   * Group to the tenant ids its members may register for. A group is named
   * by the value the identity provider puts into the token: with AWS IAM
   * Identity Center over SAML that is the group's id, not its name.
   */
  readonly groupTenantMap: Readonly<Record<string, readonly string[]>>;
  readonly allowedOrigins: readonly string[];
  readonly logRetention?: RetentionDays;
  readonly logsKey?: IKey;
  /** Cells; those with `containment` set can be contained from the portal. */
  readonly cells?: readonly PortalCell[];
  /**
   * An operator-provisioned Amazon SNS topic that is told when a background
   * containment sweep could not be processed. Without it the alarm exists and
   * notifies nobody.
   */
  readonly alarmTopicArn?: string;
  /**
   * Release approval (opt-in). Adds one function with a role of its own that
   * answers the production approval of the pipelines the cells name, and its
   * two routes. Needs at least one cell with `pipelineName`. Off by default:
   * the stack then has no role that can answer an approval.
   */
  readonly releaseApproval?: boolean;
  /**
   * Change proposals (opt-in). Adds two functions, each with a role of its
   * own, and their four routes: one records a proposal, the other a decision
   * on it. Off by default.
   */
  readonly changeProposals?: PortalChangeProposalsProps;
}

export interface PortalChangeProposalsProps {
  /**
   * The Platform Registry, which holds the tool records a proposed tool
   * subscription is checked against. The two proposal functions read it and
   * no other Registry.
   */
  readonly toolRegistry: { readonly id: string; readonly arn: string };
}

interface ActionFunctionSpec {
  readonly id: string;
  readonly actionRole:
    | "registrar"
    | "approver"
    | "containment"
    | typeof PORTAL_RELEASE_APPROVER_ACTION_ROLE
    | typeof PORTAL_PROPOSER_ACTION_ROLE
    | typeof PORTAL_CHANGE_APPROVER_ACTION_ROLE;
  readonly roleName: string;
  readonly handler: string;
  /** Registry actions on the function's Registry, when the function reads or writes records. */
  readonly registryActions?: readonly string[];
  /**
   * The Registry the function is told of (`PORTAL_REGISTRY_ID`) and, with
   * `registryActions`, may act on. Defaults to the agent Registry.
   */
  readonly registry?: { readonly id: string; readonly arn: string };
  readonly auditActions: readonly string[];
  /** Leading-key patterns of the audit table partitions this function may read or write. */
  readonly auditKeys: readonly string[];
  /**
   * When set, reading and writing are two statements: the function writes under `auditKeys`
   * and reads (Query) under these. Without it one statement covers both with `auditKeys`.
   */
  readonly auditReadKeys?: readonly string[];
  /** Extra statements of this function only. */
  readonly statements?: PolicyStatement[];
  readonly environment?: Record<string, string>;
  /** Reserved concurrency. Defaults to 5. */
  readonly reservedConcurrency?: number;
  readonly description: string;
  /**
   * Why the function's policy holds a wildcard, when the reason of the
   * registration functions (which names Registry records) does not describe it.
   */
  readonly wildcardReason?: string;
  /** The AWS services the function calls, for the reason it runs outside a VPC. Defaults to the Registry and DynamoDB. */
  readonly endpoints?: string;
}

/**
 * The audit statements of one function. With `readKeys`, writing and reading are separate
 * statements with their own leading-key patterns; without, one statement covers both.
 * Every statement carries the leading-key condition: no function holds the table as a whole.
 */
function auditStatements(
  tableArn: string,
  actions: readonly string[],
  keys: readonly string[],
  readKeys?: readonly string[],
): PolicyStatement[] {
  const statement = (sid: string, allowed: readonly string[], leading: readonly string[]): PolicyStatement =>
    new PolicyStatement({
      sid,
      effect: Effect.ALLOW,
      actions: [...allowed],
      resources: [tableArn],
      conditions: { "ForAllValues:StringLike": { "dynamodb:LeadingKeys": [...leading] } },
    });
  if (!readKeys) return [statement("AuditTrail", actions, keys)];
  const reads = actions.filter((a) => a === "dynamodb:Query");
  const writes = actions.filter((a) => a !== "dynamodb:Query");
  return [
    ...(reads.length > 0 ? [statement("AuditTrailRead", reads, readKeys)] : []),
    ...(writes.length > 0 ? [statement("AuditTrailWrite", writes, keys)] : []),
  ];
}

/**
 * Governed registration and approval. Two functions with two roles, so that
 * separation of duties holds in IAM as well as in the authorization core:
 * the registrar function cannot decide an approval, and the approver function
 * cannot create or change a record. Both append to the audit trail and
 * neither can rewrite it.
 */
export class PortalActions extends Construct {
  readonly registrarRole: Role;
  readonly approverRole: Role;
  /** Present when at least one cell has deployed the containment target role. */
  readonly containmentRole?: Role;
  /** Role of the background sweeper function; present with `containmentRole`. */
  readonly sweeperRole?: Role;
  /** The queue of background containment sweeps; present with `containmentRole`. */
  readonly sweepQueue?: Queue;
  /** Role of the release approval function; present with `releaseApproval`. */
  readonly releaseApproverRole?: Role;
  /** Roles of the two proposal functions; present with `changeProposals`. */
  readonly proposerRole?: Role;
  readonly changeApproverRole?: Role;

  constructor(scope: Construct, id: string, props: PortalActionsProps) {
    super(scope, id);
    const stack = Stack.of(this);
    const cellsEnvironment = stack.toJsonString(
      portalCellsEnvironment(props.cells ?? [], props.environment, Aws.PARTITION),
    );

    const build = (spec: ActionFunctionSpec): { role: Role; fn: LambdaFunction; policy: ManagedPolicy } => {
      const registry = spec.registry ?? { id: props.registryId, arn: props.registryArn };
      const logs = new LogGroup(this, `${spec.id}Logs`, {
        retention: props.logRetention ?? RetentionDays.ONE_YEAR,
        removalPolicy: RemovalPolicy.DESTROY,
        encryptionKey: props.logsKey,
      });
      const role = new Role(this, `${spec.id}Role`, {
        roleName: spec.roleName,
        description: spec.description,
        assumedBy: new ServicePrincipal("lambda.amazonaws.com"),
      });
      const policy = new ManagedPolicy(this, `${spec.id}Policy`, {
        description: spec.description,
        roles: [role],
        statements: [
          new PolicyStatement({
            sid: "WriteOwnLogs",
            effect: Effect.ALLOW,
            actions: ["logs:CreateLogStream", "logs:PutLogEvents"],
            resources: [logs.logGroupArn, `${logs.logGroupArn}:*`],
          }),
          new PolicyStatement({
            sid: "Tracing",
            effect: Effect.ALLOW,
            actions: ["xray:PutTraceSegments", "xray:PutTelemetryRecords"],
            resources: ["*"],
          }),
          ...(spec.registryActions
            ? [
                new PolicyStatement({
                  sid: "RegistryRecords",
                  effect: Effect.ALLOW,
                  actions: [...spec.registryActions],
                  resources: [registry.arn, `${registry.arn}/record/*`],
                }),
              ]
            : []),
          ...(spec.statements ?? []),
          ...auditStatements(props.auditTable.tableArn, spec.auditActions, spec.auditKeys, spec.auditReadKeys),
        ],
      });
      const fn = new LambdaFunction(this, `${spec.id}Function`, {
        description: spec.description,
        runtime: Runtime.PYTHON_3_13,
        architecture: Architecture.ARM_64,
        handler: spec.handler,
        code: Code.fromAsset(props.codePath),
        role: role.withoutPolicyUpdates(),
        memorySize: 512,
        timeout: Duration.seconds(29),
        reservedConcurrentExecutions: spec.reservedConcurrency ?? 5,
        tracing: Tracing.ACTIVE,
        logGroup: logs,
        environment: {
          PORTAL_ENV: props.environment,
          PORTAL_ACTION_ROLE: spec.actionRole,
          PORTAL_REGISTRY_ID: registry.id,
          PORTAL_REGISTRY_REGION: stack.region,
          PORTAL_AUDIT_TABLE: props.auditTable.tableName,
          PORTAL_IDENTITY_PROVIDER: props.identityProvider,
          PORTAL_JWT_ISSUER: props.jwtIssuer,
          PORTAL_JWT_AUDIENCE: stack.toJsonString(props.jwtAudience),
          ...(props.jwksUrl ? { PORTAL_JWKS_URL: props.jwksUrl } : {}),
          PORTAL_GROUP_ROLE_MAP: JSON.stringify(props.groupRoleMap),
          PORTAL_GROUP_TENANT_MAP: JSON.stringify(props.groupTenantMap),
          PORTAL_ALLOWED_ORIGINS: stack.toJsonString(props.allowedOrigins),
          // Configuration only: the registrar and the approver check that a registration's
          // Runtime runs in a cell of the registration's own tenant.
          PORTAL_CELLS: cellsEnvironment,
          ...(spec.environment ?? {}),
        },
      });
      fn.node.addDependency(policy);
      NagSuppressions.addResourceSuppressions(
        policy,
        [
          {
            id: "AwsSolutions-IAM5",
            reason:
              spec.wildcardReason ??
              "SEC-049: X-Ray segment writes have no resource type; Registry records are created at run time, so the statement is scoped to the records of the one Registry; log writes are scoped to the function's own log group streams.",
          },
        ],
        true,
      );
      NagSuppressions.addResourceSuppressions(
        fn,
        [
          {
            id: "AwsSolutions-L1",
            reason: "SEC-045: Python 3.13 is the runtime the blueprint's functions are built and tested on.",
          },
          {
            id: "NIST.800.53.R5-LambdaDLQ",
            reason: "SEC-008: invoked synchronously by API Gateway only; the caller receives the failure.",
          },
          {
            id: "NIST.800.53.R5-LambdaInsideVPC",
            reason: `SEC-009: calls AWS service endpoints only (${spec.endpoints ?? "Registry, DynamoDB"}) and reaches no VPC resource.`,
          },
        ],
        true,
      );
      if (!props.logsKey) {
        NagSuppressions.addResourceSuppressions(
          logs,
          [
            {
              id: "NIST.800.53.R5-CloudWatchLogGroupEncrypted",
              reason:
                "SEC-046: CloudWatch Logs encrypts log data at rest by default; a customer managed key is supplied by operators through agenticai/portalLogsKeyArn.",
            },
          ],
          true,
        );
      }
      return { role, fn, policy };
    };

    const registrar = build({
      id: "Registrar",
      actionRole: "registrar",
      roleName: portalRegistrarRoleName(props.environment),
      handler: "registrar_handler.handler",
      registryActions: PORTAL_REGISTRAR_REGISTRY_ACTIONS,
      auditActions: PORTAL_REGISTRAR_AUDIT_ACTIONS,
      auditKeys: PORTAL_REGISTRAR_AUDIT_KEYS,
      description:
        "Agent Factory Portal registrar: creates, updates, submits and deletes agent governance records. Cannot approve.",
    });
    const approver = build({
      id: "Approver",
      actionRole: "approver",
      roleName: portalApproverRoleName(props.environment),
      handler: "approver_handler.handler",
      registryActions: PORTAL_APPROVER_REGISTRY_ACTIONS,
      auditActions: PORTAL_APPROVER_AUDIT_ACTIONS,
      auditKeys: PORTAL_APPROVER_AUDIT_KEYS,
      description:
        "Agent Factory Portal approver: approves or rejects a submitted agent governance record. Cannot create or change one.",
    });
    this.registrarRole = registrar.role;
    this.approverRole = approver.role;

    // Incident containment: its own function and role. The role can only
    // assume the containment target role of cells that deployed one, read one
    // record of the agent Registry (to resolve a registered agent's Runtime
    // and tenant), and append to and read the audit trail. It holds no
    // AgentCore permission of its own and cannot change a Registry record.
    const containmentCells = (props.cells ?? []).filter((c) => c.containment);
    if (containmentCells.length > 0) {
      const cellRoles = (roleName: string): string[] => [
        ...new Set(containmentCells.map((c) => `arn:${Aws.PARTITION}:iam::${c.accountId}:role/${roleName}`)),
      ];
      const targets = cellRoles(portalContainmentTargetRoleName(props.environment));
      // The sweeper's role in each of those cells. It is a different role from the containment
      // target and holds no resource policy write.
      const sweepTargets = cellRoles(portalSweepTargetRoleName(props.environment));
      // Containment finishes in the background. The containment function answers once the deny
      // statement is verified, and leaves messages on this queue: a sweep now when the first one
      // was cut short, and later sweeps (message timers) that catch a session which started on a
      // host that had not yet applied the deny. A sweeper function consumes them.
      const sweepDeadLetters = new Queue(this, "SweepDeadLetters", {
        encryption: QueueEncryption.SQS_MANAGED,
        enforceSSL: true,
        retentionPeriod: Duration.days(14),
      });
      const sweepQueue = new Queue(this, "SweepQueue", {
        encryption: QueueEncryption.SQS_MANAGED,
        enforceSSL: true,
        // One times the sweeper's timeout: a sweep retried much later says nothing useful, and
        // the sweeper records its own failures, so a redelivery only follows a crash or a timeout.
        visibilityTimeout: PORTAL_SWEEPER_TIMEOUT,
        // The last sweep is delayed 15 minutes and can be received twice, 15 minutes apart, before
        // it is set aside: about 45 minutes. A message that outlives its retention is deleted
        // without reaching the dead-letter queue, so the retention leaves room for a throttled
        // sweeper and the failure still ends in the alarm.
        retentionPeriod: Duration.hours(4),
        deadLetterQueue: { queue: sweepDeadLetters, maxReceiveCount: 2 },
      });
      const containment = build({
        id: "Containment",
        actionRole: "containment",
        roleName: portalContainmentRoleName(props.environment),
        handler: "containment_handler.handler",
        // A contain can hold a slot for most of its timeout while it stops sessions. Refused
        // requests are cheap (nothing is looked up or written), but they share the same slots,
        // so this function gets more of them than the registration functions.
        reservedConcurrency: 20,
        registryActions: PORTAL_CONTAINMENT_REGISTRY_ACTIONS,
        auditActions: PORTAL_APPROVER_AUDIT_ACTIONS,
        // It writes a Runtime's containment history and reads that history together with the
        // sweeper's own partition. It cannot write anything under `SWEEP#`: no sweep claim, and
        // no event in the sweeper's partition. It can still write an item under `CONTAINMENT#`
        // that reads as a sweep event of the time before the split, which IAM cannot prevent
        // (see PORTAL_CONTAINMENT_AUDIT_READ_KEYS).
        auditKeys: PORTAL_CONTAINMENT_AUDIT_KEYS,
        auditReadKeys: PORTAL_CONTAINMENT_AUDIT_READ_KEYS,
        statements: [
          new PolicyStatement({
            sid: "AssumeCellContainmentTarget",
            effect: Effect.ALLOW,
            actions: ["sts:AssumeRole"],
            resources: targets,
          }),
          // The containment function sends. The sweeper, with a role of its own, receives and
          // deletes; this role cannot take a message off the queue.
          new PolicyStatement({
            sid: "SweepQueue",
            effect: Effect.ALLOW,
            actions: [...PORTAL_CONTAINMENT_QUEUE_ACTIONS],
            resources: [sweepQueue.queueArn],
          }),
        ],
        environment: {
          PORTAL_SWEEP_QUEUE_URL: sweepQueue.queueUrl,
        },
        description:
          "Agent Factory Portal containment: blocks and unblocks invocation of a Runtime and stops its sessions, through the containment target role of the agent's cell. Cannot invoke, change or delete anything.",
      });
      this.containmentRole = containment.role;

      // The sweeper has a role of its own, so that IAM and not the sweeper's code keeps it from
      // containing or releasing a Runtime: it can assume only the sweep target role of each
      // cell (which holds no resource policy write), take messages from the queue but not send
      // one, read a Runtime's history, and write only into its own partition of the audit
      // table. It holds no Registry action.
      const sweeperLogs = new LogGroup(this, "SweeperLogs", {
        retention: props.logRetention ?? RetentionDays.ONE_YEAR,
        removalPolicy: RemovalPolicy.DESTROY,
        encryptionKey: props.logsKey,
      });
      const sweeperDescription =
        "Agent Factory Portal containment sweeper: stops the sessions of a contained Runtime in the background and records each sweep. Reached only through its queue; it has no route. Cannot change a resource policy.";
      const sweeperRole = new Role(this, "SweeperRole", {
        roleName: portalSweeperRoleName(props.environment),
        description: sweeperDescription,
        assumedBy: new ServicePrincipal("lambda.amazonaws.com"),
      });
      const sweeperPolicy = new ManagedPolicy(this, "SweeperPolicy", {
        description: sweeperDescription,
        roles: [sweeperRole],
        statements: [
          new PolicyStatement({
            sid: "WriteOwnLogs",
            effect: Effect.ALLOW,
            actions: ["logs:CreateLogStream", "logs:PutLogEvents"],
            resources: [sweeperLogs.logGroupArn, `${sweeperLogs.logGroupArn}:*`],
          }),
          new PolicyStatement({
            sid: "Tracing",
            effect: Effect.ALLOW,
            actions: ["xray:PutTraceSegments", "xray:PutTelemetryRecords"],
            resources: ["*"],
          }),
          new PolicyStatement({
            sid: "AssumeCellSweepTarget",
            effect: Effect.ALLOW,
            actions: ["sts:AssumeRole"],
            resources: sweepTargets,
          }),
          new PolicyStatement({
            sid: "SweepQueueReceive",
            effect: Effect.ALLOW,
            actions: [...PORTAL_SWEEPER_QUEUE_ACTIONS],
            resources: [sweepQueue.queueArn],
          }),
          ...auditStatements(
            props.auditTable.tableArn,
            PORTAL_APPROVER_AUDIT_ACTIONS,
            PORTAL_SWEEPER_AUDIT_KEYS,
            PORTAL_SWEEPER_AUDIT_READ_KEYS,
          ),
        ],
      });
      this.sweeperRole = sweeperRole;
      NagSuppressions.addResourceSuppressions(
        sweeperPolicy,
        [
          {
            id: "AwsSolutions-IAM5",
            reason:
              "SEC-049: X-Ray segment writes have no resource type; log writes are scoped to the function's own log group streams. Every other statement names its resources: the sweep target role of each containment cell, the one sweep queue, and the audit table under leading-key conditions.",
          },
        ],
        true,
      );

      // Who may do what with a message, whatever a principal's own policy allows. Sending starts
      // a sweep, so only the containment function sends. Taking a message off the queue makes a
      // scheduled sweep disappear, so only the sweeper (whose role the event source mapping
      // polls with) receives, deletes or hides one. Nobody purges, the two functions included.
      // The sweeper treats every message as untrusted input anyway.
      //
      // The take statement also leaves the containment role out of its Deny. That grants it
      // nothing: the queue policy allows nothing, and the role's own policy holds SendMessage
      // only (PORTAL_CONTAINMENT_QUEUE_ACTIONS). It is there for the upgrade of a portal whose
      // sweeper still runs under the containment role. AWS Lambda deactivates an event source
      // mapping whose ReceiveMessage is refused, and CloudFormation does not switch it back on.
      // So no step of that update may refuse the poller, under either role:
      //   1. this queue policy (after the sweeper role exists) admits both roles;
      //   2. the sweeper function switches to its own role (after this policy and its own);
      //   3. the containment role's policy loses the receive actions (after the function).
      // The dependencies below give that order.
      sweepQueue.addToResourcePolicy(
        new PolicyStatement({
          sid: "OnlyTheContainmentFunctionSends",
          effect: Effect.DENY,
          principals: [new AnyPrincipal()],
          actions: [...PORTAL_SWEEP_SEND_ACTIONS],
          resources: [sweepQueue.queueArn],
          conditions: { ArnNotEquals: { "aws:PrincipalArn": containment.role.roleArn } },
        }),
      );
      sweepQueue.addToResourcePolicy(
        new PolicyStatement({
          sid: "OnlyTheSweeperTakesMessages",
          effect: Effect.DENY,
          principals: [new AnyPrincipal()],
          actions: [...PORTAL_SWEEP_TAKE_ACTIONS],
          resources: [sweepQueue.queueArn],
          conditions: { ArnNotEquals: { "aws:PrincipalArn": [sweeperRole.roleArn, containment.role.roleArn] } },
        }),
      );
      sweepQueue.addToResourcePolicy(
        new PolicyStatement({
          sid: "NobodyPurges",
          effect: Effect.DENY,
          principals: [new AnyPrincipal()],
          actions: [...PORTAL_SWEEP_PURGE_ACTIONS],
          resources: [sweepQueue.queueArn],
        }),
      );

      const sweeper = new LambdaFunction(this, "SweeperFunction", {
        description: sweeperDescription,
        runtime: Runtime.PYTHON_3_13,
        architecture: Architecture.ARM_64,
        handler: "sweep_handler.handler",
        code: Code.fromAsset(props.codePath),
        // Permissions come only from the managed policy above.
        role: sweeperRole.withoutPolicyUpdates(),
        memorySize: 512,
        timeout: PORTAL_SWEEPER_TIMEOUT,
        reservedConcurrentExecutions: PORTAL_SWEEPER_CONCURRENCY,
        tracing: Tracing.ACTIVE,
        logGroup: sweeperLogs,
        environment: {
          PORTAL_ENV: props.environment,
          PORTAL_ACTION_ROLE: "sweeper",
          PORTAL_REGISTRY_REGION: stack.region,
          PORTAL_AUDIT_TABLE: props.auditTable.tableName,
          // Each containment cell carries `sweepRoleArn`, the role this function assumes there.
          PORTAL_CELLS: cellsEnvironment,
        },
      });
      // The function, and with it the event source mapping, must not start before its permissions
      // exist: its own policy, and the queue policy that leaves its role out of the Deny.
      sweeper.node.addDependency(sweeperPolicy);
      // The statements above created the queue's one policy resource, under the id `Policy`.
      sweeper.node.addDependency(sweepQueue.node.findChild("Policy"));
      sweeper.addEventSource(
        new SqsEventSource(sweepQueue, { batchSize: 1, maxConcurrency: PORTAL_SWEEPER_CONCURRENCY }),
      );
      // On an upgrade the containment role is the one the mapping still polls with. It keeps
      // the receive actions until the sweeper function has switched to its own role.
      containment.policy.node.addDependency(sweeper);
      const stuckSweeps = new Alarm(this, "SweepDeadLettersAlarm", {
        alarmDescription:
          "A background containment sweep of the Agent Factory Portal could not be processed twice and was set aside. Sessions of a contained agent may still be running: contain it again, and look at the sweeper's log.",
        metric: sweepDeadLetters.metricApproximateNumberOfMessagesVisible({ period: Duration.minutes(1) }),
        threshold: 1,
        evaluationPeriods: 1,
        comparisonOperator: ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
        treatMissingData: TreatMissingData.NOT_BREACHING,
      });
      // A sweep that waits is not in the dead-letter queue, and one that outlives the queue's
      // retention is discarded without ever reaching it. So the wait itself is watched.
      const waitingSweeps = new Alarm(this, "SweepBacklogAlarm", {
        alarmDescription:
          "Background containment sweeps of the Agent Factory Portal have been waiting for more than an hour: the sweeper is failing or not keeping up. A sweep that waits four hours is discarded. Look at the sweeper's log and its concurrency.",
        metric: sweepQueue.metricApproximateAgeOfOldestMessage({ period: Duration.minutes(5) }),
        threshold: PORTAL_SWEEP_BACKLOG_SECONDS,
        evaluationPeriods: 1,
        comparisonOperator: ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
        treatMissingData: TreatMissingData.NOT_BREACHING,
      });
      if (props.alarmTopicArn) {
        const topic = Topic.fromTopicArn(this, "AlarmTopic", props.alarmTopicArn);
        stuckSweeps.addAlarmAction(new SnsAction(topic));
        waitingSweeps.addAlarmAction(new SnsAction(topic));
      }
      NagSuppressions.addResourceSuppressions(
        sweeper,
        [
          {
            id: "AwsSolutions-L1",
            reason: "SEC-045: Python 3.13 is the runtime the blueprint's functions are built and tested on.",
          },
          {
            id: "NIST.800.53.R5-LambdaDLQ",
            reason:
              "SEC-051: invoked only from its queue, which redrives a message that failed twice to a dead-letter queue with an alarm; a function-level dead-letter target applies to asynchronous invocation, which this function does not receive.",
          },
          {
            id: "NIST.800.53.R5-LambdaInsideVPC",
            reason: "SEC-009: calls AWS service endpoints only (STS, AgentCore, CloudWatch Logs, DynamoDB) and reaches no VPC resource.",
          },
        ],
        true,
      );
      if (!props.logsKey) {
        NagSuppressions.addResourceSuppressions(
          sweeperLogs,
          [
            {
              id: "NIST.800.53.R5-CloudWatchLogGroupEncrypted",
              reason:
                "SEC-046: CloudWatch Logs encrypts log data at rest by default; a customer managed key is supplied by operators through agenticai/portalLogsKeyArn.",
            },
          ],
          true,
        );
      }
      for (const alarm of props.alarmTopicArn ? [] : [stuckSweeps, waitingSweeps]) {
        NagSuppressions.addResourceSuppressions(
          alarm,
          [
            {
              id: "NIST.800.53.R5-CloudWatchAlarmAction",
              reason:
                "SEC-052: the notification topic is operator-provisioned and passed through agenticai/portalAlarmTopicArn, like the log keys; the stack creates no topic and no subscription. Without it the alarm state is still recorded and visible.",
            },
          ],
          true,
        );
      }
      this.sweepQueue = sweepQueue;
      const containmentIntegration = new HttpLambdaIntegration("PortalContainment", containment.fn);
      for (const action of ["contain", "release"]) {
        const routes = props.httpApi.addRoutes({
          path: `/api/v1/agents/{agent_id}/containment/${action}`,
          methods: [HttpMethod.POST],
          integration: containmentIntegration,
          authorizer: props.authorizer,
        });
        // An emergency action must not be throttled by traffic on the other routes.
        throttlePortalRoute(props.httpApi, routes, PORTAL_CONTAINMENT_ROUTE_THROTTLE);
      }
    }

    const registrarIntegration = new HttpLambdaIntegration("PortalRegistrar", registrar.fn);
    const approverIntegration = new HttpLambdaIntegration("PortalApprover", approver.fn);
    const route = (
      path: string,
      methods: HttpMethod[],
      integration: HttpLambdaIntegration,
    ): void => {
      props.httpApi.addRoutes({ path, methods, integration, authorizer: props.authorizer });
    };
    route("/api/v1/registrations", [HttpMethod.POST], registrarIntegration);
    route("/api/v1/registrations/{record_id}", [HttpMethod.PUT, HttpMethod.DELETE], registrarIntegration);
    route("/api/v1/registrations/{record_id}/submit", [HttpMethod.POST], registrarIntegration);
    route("/api/v1/registrations/{record_id}/approve", [HttpMethod.POST], approverIntegration);
    route("/api/v1/registrations/{record_id}/reject", [HttpMethod.POST], approverIntegration);
    // An agent's life after approval. Both are decisions, so they belong to the approver
    // function: retiring sets the record's status, and a review attestation writes the audit
    // trail only. The registrar function cannot do either.
    route("/api/v1/registrations/{record_id}/retire", [HttpMethod.POST], approverIntegration);
    route("/api/v1/registrations/{record_id}/review", [HttpMethod.POST], approverIntegration);

    // Release approval: its own function and role. The role can read the state, the declaration
    // and the action executions of the pipelines the cells name, answer the production approval
    // of each, append to its own partition of the audit trail, and read the decisions on a
    // Workstream's proposals. It holds no Registry action, assumes no role in a cell, and cannot
    // start, stop, retry or change a pipeline.
    if (props.releaseApproval) {
      // Each name is checked before it is written into an ARN: a pattern in its place would be
      // the production approval of more pipelines than the cells name.
      const pipelines = portalPipelineNames(props.cells ?? []);
      if (pipelines.length === 0) {
        throw new Error(
          "Portal actions: release approval needs at least one cell with pipelineName. " +
            "The release approval function may answer the production approval of the pipelines the cells name, and of no other.",
        );
      }
      const codepipeline = `arn:${Aws.PARTITION}:codepipeline:${stack.region}:${stack.account}`;
      const releaseApprover = build({
        id: "ReleaseApprover",
        actionRole: PORTAL_RELEASE_APPROVER_ACTION_ROLE,
        roleName: portalReleaseApproverRoleName(props.environment),
        handler: PORTAL_RELEASE_APPROVER_HANDLER,
        reservedConcurrency: PORTAL_RELEASE_APPROVER_CONCURRENCY,
        auditActions: PORTAL_APPROVER_AUDIT_ACTIONS,
        auditKeys: PORTAL_RELEASE_APPROVER_AUDIT_KEYS,
        auditReadKeys: PORTAL_RELEASE_APPROVER_AUDIT_READ_KEYS,
        statements: [
          new PolicyStatement({
            sid: "ReadReleasePipelines",
            effect: Effect.ALLOW,
            actions: [...PORTAL_RELEASE_APPROVER_PIPELINE_READ_ACTIONS],
            resources: pipelines.map((name) => `${codepipeline}:${name}`),
          }),
          // One resource for each approval action: `<pipeline>/<stage>/<action>`. No pattern, so
          // an approval this list does not name is not the function's to answer.
          new PolicyStatement({
            sid: "AnswerProductionApproval",
            effect: Effect.ALLOW,
            actions: [...PORTAL_RELEASE_APPROVER_DECISION_ACTIONS],
            resources: portalReleaseApprovalTargets(props.cells ?? []).map((target) => `${codepipeline}:${target}`),
          }),
        ],
        wildcardReason:
          "SEC-049: X-Ray segment writes have no resource type; log writes are scoped to the function's own log group streams. Every other statement names its resources: the pipelines the cells name, the production approval actions of each by exact name, and the audit table under leading-key conditions.",
        endpoints: "AWS CodePipeline, DynamoDB",
        description:
          "Agent Factory Portal release approver: answers the production approval of the Workload pipelines the cells name, with a person's decision and reason. Cannot start, stop, retry or change a pipeline, and cannot answer any other approval.",
      });
      this.releaseApproverRole = releaseApprover.role;
      const releaseIntegration = new HttpLambdaIntegration("PortalReleaseApprover", releaseApprover.fn);
      for (const decision of ["approve", "reject"]) {
        const routes = props.httpApi.addRoutes({
          path: `/api/v1/agents/{agent_id}/release/${decision}`,
          methods: [HttpMethod.POST],
          integration: releaseIntegration,
          authorizer: props.authorizer,
        });
        // A budget of its own for each: traffic on the other routes cannot use it up.
        throttlePortalRoute(props.httpApi, routes, PORTAL_RELEASE_ROUTE_THROTTLE);
      }
    }

    // Change proposals: two functions and two roles. Each role reads the tool records of the
    // Platform Registry, may assume the fleet reader of the accounts whose reader trusts it, and
    // reads both partitions of a Workstream's proposals. They differ in the one thing each may
    // write: a proposal, or a decision on one.
    if (props.changeProposals) {
      const { toolRegistry } = props.changeProposals;
      // The fleet reader of each account that said its reader trusts the two functions, by exact
      // ARN and of no other account: a reader that does not trust them would refuse them, and
      // the refusal would be an entry in an account that granted nothing.
      const readers = portalProposalCheckAccountIds(props.cells ?? []).map(
        (accountId) => `arn:${Aws.PARTITION}:iam::${accountId}:role/${portalFleetReaderRoleName(props.environment)}`,
      );
      // The two functions are told which cells those are (`proposalChecks`); no other action
      // function is.
      const proposalCells = stack.toJsonString(
        portalCellsEnvironment(props.cells ?? [], props.environment, Aws.PARTITION, { proposalGrants: true }),
      );
      // A statement belongs to one policy, so each function gets its own.
      const cellReads = (): PolicyStatement[] =>
        readers.length > 0
          ? [
              new PolicyStatement({
                sid: "AssumeCellFleetReader",
                effect: Effect.ALLOW,
                actions: ["sts:AssumeRole"],
                resources: readers,
              }),
            ]
          : [];
      const proposalFunction = (
        spec: Pick<ActionFunctionSpec, "id" | "actionRole" | "roleName" | "handler" | "auditKeys" | "description">,
      ): { role: Role; fn: LambdaFunction; policy: ManagedPolicy } =>
        build({
          ...spec,
          reservedConcurrency: PORTAL_PROPOSAL_FUNCTION_CONCURRENCY,
          registry: toolRegistry,
          registryActions: PORTAL_PROPOSAL_REGISTRY_ACTIONS,
          auditActions: PORTAL_APPROVER_AUDIT_ACTIONS,
          auditReadKeys: PORTAL_PROPOSAL_AUDIT_READ_KEYS,
          statements: cellReads(),
          environment: { PORTAL_CELLS: proposalCells },
          wildcardReason:
            "SEC-049: X-Ray segment writes have no resource type; tool records are created by the Platform pipeline after synthesis, so the two Registry reads are scoped to the records of the Platform Registry; log writes are scoped to the function's own log group streams. Every other statement names its resources: the fleet reader role of each cell, and the audit table under leading-key conditions.",
          endpoints: "Registry, STS, AgentCore, CloudWatch, DynamoDB",
        });
      const proposer = proposalFunction({
        id: "Proposer",
        actionRole: PORTAL_PROPOSER_ACTION_ROLE,
        roleName: portalProposerRoleName(props.environment),
        handler: PORTAL_PROPOSER_HANDLER,
        auditKeys: PORTAL_PROPOSER_AUDIT_KEYS,
        description:
          "Agent Factory Portal proposer: records a proposed change to what a Workstream's pipeline deploys, or its withdrawal by the person who proposed it. Cannot record a decision on a proposal and changes nothing in a cell, a Registry or a pipeline.",
      });
      const changeApprover = proposalFunction({
        id: "ChangeApprover",
        actionRole: PORTAL_CHANGE_APPROVER_ACTION_ROLE,
        roleName: portalChangeApproverRoleName(props.environment),
        handler: PORTAL_CHANGE_APPROVER_HANDLER,
        auditKeys: PORTAL_CHANGE_APPROVER_AUDIT_KEYS,
        description:
          "Agent Factory Portal change approver: records a second person's approval or rejection of a proposed change, and the change descriptor of an approval. Cannot record a proposal and changes nothing in a cell, a Registry or a pipeline.",
      });
      this.proposerRole = proposer.role;
      this.changeApproverRole = changeApprover.role;
      const serve = (paths: readonly string[], name: string, fn: LambdaFunction): void => {
        const integration = new HttpLambdaIntegration(name, fn);
        for (const path of paths) {
          const routes = props.httpApi.addRoutes({
            path,
            methods: [HttpMethod.POST],
            integration,
            authorizer: props.authorizer,
          });
          // A budget of its own for each: traffic on the other routes cannot use it up.
          throttlePortalRoute(props.httpApi, routes, PORTAL_PROPOSAL_ROUTE_THROTTLE);
        }
      };
      serve(PORTAL_PROPOSER_ROUTES, "PortalProposer", proposer.fn);
      serve(PORTAL_CHANGE_APPROVER_ROUTES, "PortalChangeApprover", changeApprover.fn);
    }
  }
}
