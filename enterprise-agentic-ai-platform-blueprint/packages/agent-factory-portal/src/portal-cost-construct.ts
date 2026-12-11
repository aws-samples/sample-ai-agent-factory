/*
 * Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
 * SPDX-License-Identifier: MIT-0
 */
import { Aws, Duration, RemovalPolicy, Stack } from "aws-cdk-lib";
import { Alarm, ComparisonOperator, TreatMissingData } from "aws-cdk-lib/aws-cloudwatch";
import { SnsAction } from "aws-cdk-lib/aws-cloudwatch-actions";
import { AttributeType, BillingMode, Table, TableEncryption } from "aws-cdk-lib/aws-dynamodb";
import { Rule, Schedule } from "aws-cdk-lib/aws-events";
import { LambdaFunction as LambdaFunctionTarget } from "aws-cdk-lib/aws-events-targets";
import { Effect, ManagedPolicy, PolicyStatement, Role, ServicePrincipal } from "aws-cdk-lib/aws-iam";
import { IKey } from "aws-cdk-lib/aws-kms";
import { Architecture, Code, Function as LambdaFunction, Runtime, Tracing } from "aws-cdk-lib/aws-lambda";
import { LogGroup, RetentionDays } from "aws-cdk-lib/aws-logs";
import { Topic } from "aws-cdk-lib/aws-sns";
import { NagSuppressions } from "cdk-nag";
import { Construct } from "constructs";
import {
  PortalEnvironment,
  portalBillingTagReaderRoleName,
  portalCostCollectorRoleName,
  portalCostReaderRoleName,
  portalCostScheduleName,
  portalFleetReaderRoleName,
} from "./naming";
import { PORTAL_COST_SNAPSHOT_KEYS, PortalCell, portalCostAccountIds } from "./portal-api-construct";

/**
 * Hours between two collections. The default is twelve: AWS Cost Explorer
 * refreshes its data up to three times a day (documented), so a shorter
 * interval mostly reads the same figures again, and every request is billed.
 */
export const PORTAL_COST_REFRESH_HOURS_DEFAULT = 12;
export const PORTAL_COST_REFRESH_HOURS_MIN = 6;
export const PORTAL_COST_REFRESH_HOURS_MAX = 24;

/** Refuses, at synthesis, a refresh interval that is not a whole number of hours from 6 to 24. */
export function assertPortalCostRefreshHours(hours: number): void {
  if (
    !Number.isInteger(hours) ||
    hours < PORTAL_COST_REFRESH_HOURS_MIN ||
    hours > PORTAL_COST_REFRESH_HOURS_MAX
  ) {
    throw new Error(
      `Portal cost: the refresh interval must be a whole number of hours from ${PORTAL_COST_REFRESH_HOURS_MIN} to ${PORTAL_COST_REFRESH_HOURS_MAX} (got '${String(hours)}'). ` +
        "Each collection is billed by AWS Cost Explorer per request, and its data changes a few times a day at most.",
    );
  }
}

/** Entry point of the collector in the API bundle, and the file the bundle must hold for it. */
export const PORTAL_COST_COLLECTOR_HANDLER = "cost_handler.handler";
export const PORTAL_COST_COLLECTOR_FILE = "cost_handler.py";

/** What the collector function is told its part is (`PORTAL_ACTION_ROLE`), as the sweeper is told `sweeper`. */
export const PORTAL_COST_COLLECTOR_ACTION_ROLE = "cost-collector";

/**
 * The collector's own limit. One run asks AWS Cost Explorer three questions
 * for each account with a cost reader (each of at most five pages), and
 * AWS Budgets one for each cell of those accounts.
 */
export const PORTAL_COST_COLLECTOR_TIMEOUT = Duration.seconds(120);

/**
 * What the collector does with the snapshot table: it writes an item, whole.
 * It cannot read the table back, delete an item or change the table.
 */
export const PORTAL_COST_COLLECTOR_SNAPSHOT_ACTIONS: readonly string[] = ["dynamodb:PutItem"];

/** The optional role in the management (payer) account that reads cost allocation tag status. */
export interface PortalBillingReader {
  /** The management (payer) account, where the `agent-factory-portal-billing-reader` stage was deployed. */
  readonly accountId: string;
  /** The external id that stage was deployed with. */
  readonly externalId: string;
}

/**
 * The cells as the cost collector reads them (`PORTAL_CELLS` of that function
 * only): the cells of every account that deployed a cost reader, each with
 * the ARN of that role (`costRoleArn`), and nothing the collector has no use
 * for. It is not told of containment, of what a cell granted on its fleet
 * reader, or of a cell in an account without a cost reader, so its
 * configuration changes only when the cost grants do.
 *
 * `readerRoleArn` is there because the functions' common parser of a cell
 * requires it. The collector's role cannot assume it.
 */
export function portalCostCellsEnvironment(
  cells: readonly PortalCell[],
  environment: PortalEnvironment,
  partition: string,
): Record<string, unknown>[] {
  const accounts = new Set(portalCostAccountIds(cells));
  return cells
    .filter((cell) => accounts.has(cell.accountId))
    .map((cell) => ({
      tenantId: cell.tenantId,
      agentId: cell.agentId,
      applicationId: cell.applicationId,
      environment: cell.environment,
      accountId: cell.accountId,
      accountAlias: cell.accountAlias,
      region: cell.region,
      readerRoleArn: `arn:${partition}:iam::${cell.accountId}:role/${portalFleetReaderRoleName(environment)}`,
      externalId: cell.externalId,
      costRoleArn: `arn:${partition}:iam::${cell.accountId}:role/${portalCostReaderRoleName(environment)}`,
    }));
}

export interface PortalCostProps {
  readonly environment: PortalEnvironment;
  /** Directory holding the built API bundle (same bundle as the read API; `cost_handler.py` at its root). */
  readonly codePath: string;
  /** The portal's cells. Those of an account with `cost` are collected; the others are left alone. */
  readonly cells: readonly PortalCell[];
  /** Hours between two collections, 6 to 24. Defaults to 12. */
  readonly refreshHours?: number;
  /** The optional role in the management (payer) account that reads which cost allocation tags are active. */
  readonly billingReader?: PortalBillingReader;
  readonly logRetention?: RetentionDays;
  /** Operator-provisioned key for the collector's log group (see `PortalApiProps.logsKey`). */
  readonly logsKey?: IKey;
  /**
   * An operator-provisioned Amazon SNS topic that is told when a collection
   * failed. Without it the alarm exists and notifies nobody.
   */
  readonly alarmTopicArn?: string;
}

/**
 * Billed cost for the portal (opt-in): a scheduled collector, the table it
 * writes, and nothing a request can reach.
 *
 * Every request to the AWS Cost Explorer API is billed, and a signed-in
 * person can send the portal as many requests as the edge lets through. So
 * no request path may call Cost Explorer. The collector does, on a schedule:
 * it assumes the cost reader role of each account that deployed one, asks
 * AWS Cost Explorer and AWS Budgets, and writes one item per account and one
 * for the run to the snapshot table. The read API serves that table and
 * holds no billing action. What the feature costs in Cost Explorer requests
 * is then fixed by the schedule.
 *
 * The collector has a role of its own, like the other functions that reach
 * into a cell:
 *   - it may assume the cost reader role of the accounts that deployed one,
 *     by exact ARN, and the billing tag reader of the management account when
 *     one is configured. It cannot assume a fleet reader, a containment
 *     target or a sweep target, and none of the portal's other roles can
 *     assume a cost reader;
 *   - it may put an item into the snapshot table, under the cost partition.
 *     It cannot read, delete or change the table;
 *   - it holds no AWS Cost Explorer or AWS Budgets action of its own, no
 *     Registry action and no AgentCore action.
 *
 * It has no route and no authorizer: nothing a caller of the portal sends
 * reaches it. Amazon EventBridge invokes it, and so can whoever may invoke
 * functions in the Platform account, which is why it takes nothing from the
 * event. Each such run is billed by AWS Cost Explorer like a scheduled one;
 * the function runs one at a time.
 *
 * A failed run is not tried again at once: a retry would ask AWS Cost
 * Explorer the same billed questions. The next scheduled run is the retry,
 * the alarm says that a run failed, and the read API says how old the
 * snapshot is.
 */
export class PortalCost extends Construct {
  /** The snapshot the read API serves. */
  readonly table: Table;
  /** The only principal a cost reader role, and the billing tag reader, trust. */
  readonly collectorRole: Role;
  readonly collector: LambdaFunction;
  readonly schedule: Rule;
  readonly errorsAlarm: Alarm;
  readonly refreshHours: number;
  /** The accounts whose cost reader the collector may assume, in order. */
  readonly costAccountIds: readonly string[];

  constructor(scope: Construct, id: string, props: PortalCostProps) {
    super(scope, id);
    const stack = Stack.of(this);
    this.refreshHours = props.refreshHours ?? PORTAL_COST_REFRESH_HOURS_DEFAULT;
    assertPortalCostRefreshHours(this.refreshHours);
    if (props.billingReader) {
      if (!/^\d{12}$/.test(props.billingReader.accountId)) {
        throw new Error("Portal cost: the billing reader's accountId must be 12 digits.");
      }
      if (!/^[\w+=,.@:/-]{16,128}$/.test(props.billingReader.externalId)) {
        throw new Error("Portal cost: the billing reader's externalId must be 16 to 128 characters of [A-Za-z0-9_+=,.@:/-].");
      }
    }
    this.costAccountIds = portalCostAccountIds(props.cells);
    // A cost reader is one role per account and asks for one external id. Cells of one account
    // that name different ones would leave the collector presenting whichever it met first. The
    // message names the cells, not the account: an account id has no place in a build log.
    for (const accountId of this.costAccountIds) {
      const inAccount = props.cells.filter((cell) => cell.accountId === accountId);
      if (new Set(inAccount.map((cell) => cell.externalId)).size > 1) {
        throw new Error(
          `Portal cost: the cells ${inAccount.map((cell) => `${cell.tenantId}/${cell.agentId}`).join(", ")} are in one account and name different external ids. ` +
            "The cost reader of an account is one role with one external id; give its cells the same one.",
        );
      }
    }

    // What the collector stored last, and nothing older: one item per account and one for the
    // run, each replaced by the next run. AWS Cost Explorer keeps the history. Nothing here
    // cannot be collected again, so the table goes with the stack in every environment.
    this.table = new Table(this, "Snapshots", {
      partitionKey: { name: "pk", type: AttributeType.STRING },
      sortKey: { name: "sk", type: AttributeType.STRING },
      billingMode: BillingMode.PAY_PER_REQUEST,
      // Encrypted at rest with an AWS owned key: the stack's execution role
      // then needs no KMS permission (see portal-api-construct on key custody).
      encryption: TableEncryption.DEFAULT,
      pointInTimeRecoverySpecification: { pointInTimeRecoveryEnabled: true },
      removalPolicy: RemovalPolicy.DESTROY,
    });
    NagSuppressions.addResourceSuppressions(
      this.table,
      [
        {
          id: "NIST.800.53.R5-DynamoDBInBackupPlan",
          reason:
            "SEC-048: the table holds the last cost snapshot only, which the next scheduled collection writes again from AWS Cost Explorer; it has point-in-time recovery, and enrolling it in an AWS Backup plan is the adopter's organization-wide backup policy, not a stack resource.",
        },
      ],
      true,
    );

    const logs = new LogGroup(this, "CollectorLogs", {
      retention: props.logRetention ?? RetentionDays.ONE_YEAR,
      removalPolicy: RemovalPolicy.DESTROY,
      encryptionKey: props.logsKey,
    });
    const description =
      "Agent Factory Portal cost collector: on a schedule, reads cost and budgets through the cost reader role of each account that deployed one and stores a snapshot. It has no route; no request to the portal runs it.";
    this.collectorRole = new Role(this, "CollectorRole", {
      roleName: portalCostCollectorRoleName(props.environment),
      description,
      assumedBy: new ServicePrincipal("lambda.amazonaws.com"),
    });
    const costReaders = this.costAccountIds.map(
      (accountId) => `arn:${Aws.PARTITION}:iam::${accountId}:role/${portalCostReaderRoleName(props.environment)}`,
    );
    const policy = new ManagedPolicy(this, "CollectorPolicy", {
      description,
      roles: [this.collectorRole],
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
        // Exact ARNs, one per account that deployed a cost reader. With no such account the
        // statement is left out: the collector then runs and has nobody to ask.
        ...(costReaders.length > 0
          ? [
              new PolicyStatement({
                sid: "AssumeCellCostReader",
                effect: Effect.ALLOW,
                actions: ["sts:AssumeRole"],
                resources: costReaders,
              }),
            ]
          : []),
        ...(props.billingReader
          ? [
              new PolicyStatement({
                sid: "AssumeBillingTagReader",
                effect: Effect.ALLOW,
                actions: ["sts:AssumeRole"],
                resources: [
                  `arn:${Aws.PARTITION}:iam::${props.billingReader.accountId}:role/${portalBillingTagReaderRoleName(props.environment)}`,
                ],
              }),
            ]
          : []),
        new PolicyStatement({
          sid: "WriteCostSnapshot",
          effect: Effect.ALLOW,
          actions: [...PORTAL_COST_COLLECTOR_SNAPSHOT_ACTIONS],
          resources: [this.table.tableArn],
          conditions: { "ForAllValues:StringLike": { "dynamodb:LeadingKeys": [...PORTAL_COST_SNAPSHOT_KEYS] } },
        }),
      ],
    });
    NagSuppressions.addResourceSuppressions(
      policy,
      [
        {
          id: "AwsSolutions-IAM5",
          reason:
            "SEC-049: X-Ray segment writes have no resource type; log writes are scoped to the function's own log group streams. Every other statement names its resources: the cost reader role of each account that deployed one, the billing tag reader when one is configured, and the snapshot table under a leading-key condition.",
        },
      ],
      true,
    );

    this.collector = new LambdaFunction(this, "CollectorFunction", {
      description,
      runtime: Runtime.PYTHON_3_13,
      architecture: Architecture.ARM_64,
      handler: PORTAL_COST_COLLECTOR_HANDLER,
      code: Code.fromAsset(props.codePath),
      // Permissions come only from the managed policy above.
      role: this.collectorRole.withoutPolicyUpdates(),
      memorySize: 512,
      timeout: PORTAL_COST_COLLECTOR_TIMEOUT,
      // One collection at a time, whoever starts it.
      reservedConcurrentExecutions: 1,
      // A run that failed is not run again at once, and an invocation that waited an hour for
      // the function to be free is dropped: the next scheduled run does that work, and a retry
      // would ask AWS Cost Explorer the same billed questions a second and a third time.
      retryAttempts: 0,
      maxEventAge: Duration.hours(1),
      tracing: Tracing.ACTIVE,
      logGroup: logs,
      environment: {
        PORTAL_ENV: props.environment,
        PORTAL_ACTION_ROLE: PORTAL_COST_COLLECTOR_ACTION_ROLE,
        // The function's home Region, as the sweeper is told it.
        PORTAL_REGISTRY_REGION: stack.region,
        PORTAL_COST_TABLE: this.table.tableName,
        // Written into each run, so that the read API can say when a snapshot is stale.
        PORTAL_COST_REFRESH_HOURS: String(this.refreshHours),
        PORTAL_CELLS: stack.toJsonString(portalCostCellsEnvironment(props.cells, props.environment, Aws.PARTITION)),
        ...(props.billingReader
          ? {
              PORTAL_BILLING_READER_ROLE_ARN: `arn:${Aws.PARTITION}:iam::${props.billingReader.accountId}:role/${portalBillingTagReaderRoleName(props.environment)}`,
              PORTAL_BILLING_READER_EXTERNAL_ID: props.billingReader.externalId,
            }
          : {}),
      },
    });
    // The function must not run before its permissions exist.
    this.collector.node.addDependency(policy);

    // The schedule is named so that the execution role's second policy document can hold it by a
    // name pattern. It invokes the function through the function's resource policy, which names
    // this rule and no other, so the rule has no role to pass.
    this.schedule = new Rule(this, "Schedule", {
      ruleName: portalCostScheduleName(props.environment),
      description: `Agent Factory Portal (${props.environment}): runs the cost collector every ${this.refreshHours} hours.`,
      schedule: Schedule.rate(Duration.hours(this.refreshHours)),
      targets: [
        new LambdaFunctionTarget(this.collector, {
          // If the invocation itself cannot be handed to AWS Lambda, try twice more within an
          // hour and then leave it to the next schedule.
          retryAttempts: 2,
          maxEventAge: Duration.hours(1),
        }),
      ],
    });

    this.errorsAlarm = new Alarm(this, "CollectorErrorsAlarm", {
      alarmDescription:
        "A run of the cost collector of the Agent Factory Portal failed. The portal keeps showing the last snapshot it stored, and says so when that is older than twice the refresh interval. The next scheduled run tries again; look at the collector's log.",
      metric: this.collector.metricErrors({ period: Duration.minutes(5), statistic: "Sum" }),
      threshold: 1,
      evaluationPeriods: 1,
      comparisonOperator: ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
      treatMissingData: TreatMissingData.NOT_BREACHING,
    });
    if (props.alarmTopicArn) {
      this.errorsAlarm.addAlarmAction(new SnsAction(Topic.fromTopicArn(this, "AlarmTopic", props.alarmTopicArn)));
    } else {
      NagSuppressions.addResourceSuppressions(
        this.errorsAlarm,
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

    NagSuppressions.addResourceSuppressions(
      this.collector,
      [
        {
          id: "AwsSolutions-L1",
          reason: "SEC-045: Python 3.13 is the runtime the blueprint's functions are built and tested on.",
        },
        {
          id: "NIST.800.53.R5-LambdaDLQ",
          reason:
            "SEC-060: the function is invoked by its schedule and takes nothing from the event, so a failed invocation holds nothing to keep. The next scheduled run does the same work, an alarm reports the failure, and the read API reports the age of the snapshot.",
        },
        {
          id: "NIST.800.53.R5-LambdaInsideVPC",
          reason:
            "SEC-009: calls AWS service endpoints only (STS, AWS Cost Explorer, AWS Budgets, DynamoDB) and reaches no VPC resource.",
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
  }
}
