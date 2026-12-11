/*
 * Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
 * SPDX-License-Identifier: MIT-0
 */
import { Duration, RemovalPolicy, Stack } from "aws-cdk-lib";
import {
  Alarm,
  ComparisonOperator,
  TreatMissingData,
} from "aws-cdk-lib/aws-cloudwatch";
import { SnsAction } from "aws-cdk-lib/aws-cloudwatch-actions";
import {
  AttributeType,
  BillingMode,
  Table,
  TableEncryption,
} from "aws-cdk-lib/aws-dynamodb";
import { Rule, Schedule } from "aws-cdk-lib/aws-events";
import { LambdaFunction as LambdaTarget } from "aws-cdk-lib/aws-events-targets";
import {
  ManagedPolicy,
  PolicyStatement,
  Role,
  ServicePrincipal,
} from "aws-cdk-lib/aws-iam";
import type { IKey } from "aws-cdk-lib/aws-kms";
import {
  Architecture,
  Code,
  Function as LambdaFunction,
  Runtime,
  Tracing,
} from "aws-cdk-lib/aws-lambda";
import { FilterPattern, LogGroup, MetricFilter, RetentionDays } from "aws-cdk-lib/aws-logs";
import { Topic } from "aws-cdk-lib/aws-sns";
import { NagSuppressions } from "cdk-nag";
import { Construct } from "constructs";
import type { PortalEnvironment } from "./naming";
import { PORTAL_API_REGISTRY_ACTIONS } from "./portal-api-construct";

interface Registry {
  readonly id: string;
  readonly arn: string;
}

interface RegistryCacheProps {
  readonly environment: PortalEnvironment;
  readonly codePath: string;
  readonly registryId: string;
  readonly registryArn: string;
  readonly agentRegistry?: Registry;
  readonly discoveryRegistry?: Registry;
  readonly logsKey?: IKey;
  readonly alarmTopicArn?: string;
}

/** Immutable Registry revisions shared by read Lambda environments. Only the scheduled function writes them. */
export class PortalRegistryCache extends Construct {
  readonly table: Table;

  constructor(scope: Construct, id: string, props: RegistryCacheProps) {
    super(scope, id);
    this.table = new Table(this, "Descriptors", {
      tableName: `AgenticAI-AgentFactoryPortal-${props.environment}-RegistryCacheDescriptors`,
      partitionKey: { name: "recordKey", type: AttributeType.STRING },
      billingMode: BillingMode.PAY_PER_REQUEST,
      encryption: TableEncryption.DEFAULT,
      timeToLiveAttribute: "expiresAt",
      pointInTimeRecoverySpecification: { pointInTimeRecoveryEnabled: true },
      removalPolicy: RemovalPolicy.DESTROY,
    });
    const logs = new LogGroup(this, "Logs", {
      encryptionKey: props.logsKey,
      retention: RetentionDays.THREE_MONTHS,
      removalPolicy: RemovalPolicy.DESTROY,
    });
    const role = new Role(this, "Role", {
      assumedBy: new ServicePrincipal("lambda.amazonaws.com"),
    });
    const registries = [props.registryArn];
    if (props.agentRegistry) registries.push(props.agentRegistry.arn);
    if (props.discoveryRegistry) registries.push(props.discoveryRegistry.arn);
    const policy = new ManagedPolicy(this, "RefreshPolicy", {
      roles: [role],
      statements: [
        new PolicyStatement({
          actions: [...PORTAL_API_REGISTRY_ACTIONS],
          resources: registries.flatMap((arn) => [arn, `${arn}/record/*`]),
        }),
        new PolicyStatement({
          actions: ["dynamodb:BatchGetItem", "dynamodb:PutItem"],
          resources: [this.table.tableArn],
        }),
        new PolicyStatement({
          actions: ["logs:CreateLogStream", "logs:PutLogEvents"],
          resources: [logs.logGroupArn, `${logs.logGroupArn}:*`],
        }),
        new PolicyStatement({
          actions: ["xray:PutTraceSegments", "xray:PutTelemetryRecords"],
          resources: ["*"],
        }),
      ],
    });
    const warmer = new LambdaFunction(this, "Refresh", {
      code: Code.fromAsset(props.codePath),
      handler: "registry_cache_handler.handler",
      runtime: Runtime.PYTHON_3_13,
      architecture: Architecture.ARM_64,
      description:
        "Refresh versioned Registry descriptors for Agent Factory Portal readers.",
      role: role.withoutPolicyUpdates(),
      timeout: Duration.minutes(15),
      reservedConcurrentExecutions: 1,
      memorySize: 512,
      tracing: Tracing.ACTIVE,
      logGroup: logs,
      maxEventAge: Duration.minutes(15),
      retryAttempts: 0,
      environment: {
        PORTAL_REGISTRY_CACHE_TABLE: this.table.tableName,
        PORTAL_REGISTRY_REGION: Stack.of(this).region,
        PORTAL_REGISTRY_ID: props.registryId,
        PORTAL_REGISTRY_GET_INTERVAL_MS: "400",
        ...(props.agentRegistry
          ? { PORTAL_AGENT_REGISTRY_ID: props.agentRegistry.id }
          : {}),
        ...(props.discoveryRegistry
          ? { PORTAL_DISCOVERY_REGISTRY_ID: props.discoveryRegistry.id }
          : {}),
      },
    });
    warmer.node.addDependency(policy);
    new Rule(this, "Schedule", {
      ruleName: `AgenticAI-AgentFactoryPortalRegistryCache-${props.environment}`,
      schedule: Schedule.rate(Duration.minutes(15)),
      targets: [new LambdaTarget(warmer, { retryAttempts: 0 })],
    });
    const errors = new Alarm(this, "Errors", {
      alarmDescription:
        "The Portal Registry cache refresh failed. Check the refresh function and Registry throttles.",
      metric: warmer.metricErrors({
        statistic: "Sum",
        period: Duration.minutes(15),
      }),
      threshold: 1,
      comparisonOperator: ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
      evaluationPeriods: 1,
      treatMissingData: TreatMissingData.NOT_BREACHING,
    });
    const complete = new MetricFilter(this, "CompleteRefreshes", {
      logGroup: logs,
      filterPattern: FilterPattern.literal('"PORTAL_REGISTRY_CACHE_REFRESH_COMPLETE"'),
      metricNamespace: `AgentFactoryPortal/RegistryCache/${props.environment}`,
      metricName: "CompleteRefreshes",
      metricValue: "1",
      defaultValue: 0,
    });
    const stalled = new Alarm(this, "Stalled", {
      alarmDescription: "The Portal Registry cache has not completed a full refresh over four 15-minute periods. Check the schedule and worker skipped, time_limited and error counts.",
      metric: complete.metric({ statistic: "Sum", period: Duration.minutes(15) }),
      comparisonOperator: ComparisonOperator.LESS_THAN_THRESHOLD,
      threshold: 1,
      evaluationPeriods: 4,
      datapointsToAlarm: 4,
      treatMissingData: TreatMissingData.BREACHING,
    });
    if (props.alarmTopicArn) {
      const action = new SnsAction(Topic.fromTopicArn(this, "Alarms", props.alarmTopicArn));
      errors.addAlarmAction(action);
      stalled.addAlarmAction(action);
    }
    NagSuppressions.addResourceSuppressions(policy, [
      {
        id: "AwsSolutions-IAM5",
        reason:
          "Only Registry record children, log streams, and write-only X-Ray telemetry use a wildcard.",
      },
    ]);
    NagSuppressions.addResourceSuppressions(this.table, [
      {
        id: "NIST.800.53.R5-DynamoDBInBackupPlan",
        reason:
          "The table holds reconstructible Registry revisions and has point-in-time recovery.",
      },
    ]);
    NagSuppressions.addResourceSuppressions(warmer, [
      {
        id: "AwsSolutions-L1",
        reason:
          "Uses the same Python 3.13 runtime and packaged wheels as the Portal reader.",
      },
      {
        id: "NIST.800.53.R5-LambdaDLQ",
        reason:
          "The next scheduled refresh re-reads Registry revisions and the Errors alarm reports failed runs.",
      },
      {
        id: "NIST.800.53.R5-LambdaInsideVPC",
        reason:
          "The worker calls only the regional Registry and DynamoDB service endpoints.",
      },
    ]);
    if (!props.logsKey)
      NagSuppressions.addResourceSuppressions(logs, [
        {
          id: "NIST.800.53.R5-CloudWatchLogGroupEncrypted",
          reason:
            "Set portalLogsKeyArn for a customer-managed log encryption key.",
        },
      ]);
    if (!props.alarmTopicArn)
      NagSuppressions.addResourceSuppressions([errors, stalled], [
        {
          id: "NIST.800.53.R5-CloudWatchAlarmAction",
          reason:
            "portalAlarmTopicArn connects the operator's notification topic.",
        },
      ]);
  }
}
