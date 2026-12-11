import * as cdk from "aws-cdk-lib"
import * as backup from "aws-cdk-lib/aws-backup"
import * as cloudwatch from "aws-cdk-lib/aws-cloudwatch"
import * as actions from "aws-cdk-lib/aws-cloudwatch-actions"
import * as dynamodb from "aws-cdk-lib/aws-dynamodb"
import * as events from "aws-cdk-lib/aws-events"
import * as iam from "aws-cdk-lib/aws-iam"
import * as kms from "aws-cdk-lib/aws-kms"
import * as sns from "aws-cdk-lib/aws-sns"
import { Construct } from "constructs"

/** Daily retained points for the one owned feedback table; no restore authority. */
export function protectFeedback(scope: Construct, table: dynamodb.Table, name: string): void {
  const stack = cdk.Stack.of(scope)
  const key = new kms.Key(scope, "FeedbackBackupKey", {
    enableKeyRotation: true,
    removalPolicy: cdk.RemovalPolicy.RETAIN_ON_UPDATE_OR_DELETE,
  })
  const vault = new backup.BackupVault(scope, "FeedbackBackupVault", {
    backupVaultName: `${name}-feedback`,
    encryptionKey: key,
    removalPolicy: cdk.RemovalPolicy.RETAIN_ON_UPDATE_OR_DELETE,
  })
  const role = new iam.Role(scope, "FeedbackBackupRole", {
    assumedBy: new iam.ServicePrincipal("backup.amazonaws.com", {
      conditions: {
        StringEquals: { "aws:SourceAccount": stack.account },
        ArnLike: { "aws:SourceArn": stack.formatArn({ service: "backup", resource: "*" }) },
      },
    }),
  })
  // The service ceiling is exact backup authority, separate from participant IAM.
  // Do not widen the shared Workshop permissions boundary.
  const boundary = new iam.ManagedPolicy(scope, "FeedbackBackupBoundary")
  iam.PermissionsBoundary.of(role).apply(boundary)
  const add = (statement: iam.PolicyStatement): void => {
    role.addToPolicy(statement)
    boundary.addStatements(statement)
  }
  add(new iam.PolicyStatement({
    actions: ["dynamodb:DescribeTable", "dynamodb:CreateBackup",
      "dynamodb:StartAwsBackupJob", "dynamodb:ListTagsOfResource"],
    resources: [table.tableArn],
  }))
  add(new iam.PolicyStatement({
    actions: ["dynamodb:DescribeBackup", "dynamodb:DeleteBackup"],
    resources: [`${table.tableArn}/backup/*`],
  }))
  add(new iam.PolicyStatement({
    actions: ["backup:DescribeBackupVault"], resources: [vault.backupVaultArn],
  }))
  add(new iam.PolicyStatement({
    actions: ["backup:TagResource"],
    resources: [stack.formatArn({ service: "backup", resource: "recovery-point", resourceName: "*" })],
    conditions: { StringEquals: { "aws:PrincipalAccount": "${aws:ResourceAccount}" } },
  }))
  add(new iam.PolicyStatement({
    actions: ["kms:Decrypt", "kms:GenerateDataKey", "kms:DescribeKey"],
    resources: [stack.formatArn({ service: "kms", resource: "key", resourceName: "*" })],
    conditions: {
      StringEquals: { "kms:ViaService": `dynamodb.${stack.region}.amazonaws.com` },
      "ForAnyValue:StringEquals": { "kms:ResourceAliases": "alias/aws/dynamodb" },
    },
  }))
  add(new iam.PolicyStatement({
    actions: ["kms:Encrypt", "kms:Decrypt", "kms:GenerateDataKey", "kms:DescribeKey"],
    resources: [key.keyArn],
  }))
  add(new iam.PolicyStatement({
    actions: ["kms:CreateGrant"], resources: [key.keyArn],
    conditions: { Bool: { "kms:GrantIsForAWSResource": "true" } },
  }))
  const plan = new backup.BackupPlan(scope, "FeedbackBackupPlan", {
    backupPlanName: `${name}-feedback-daily`,
    backupPlanRules: [new backup.BackupPlanRule({
      ruleName: "daily-retained", backupVault: vault,
      scheduleExpression: events.Schedule.cron({ hour: "6", minute: "0" }),
      startWindow: cdk.Duration.hours(2), completionWindow: cdk.Duration.hours(6),
      deleteAfter: cdk.Duration.days(35),
      recoveryPointTags: { Purpose: "data-recovery", Workshop: "AgentCore-Platform" },
    })],
  })
  plan.addSelection("ExactFeedbackTable", {
    resources: [backup.BackupResource.fromDynamoDbTable(table)],
    role, disableDefaultBackupPolicy: true, allowRestores: false,
  })
  const topic = new sns.Topic(scope, "FeedbackBackupAlarmTopic", {
    displayName: "FAST feedback backup failures",
  })
  for (const failed of [true, false]) {
    const alarm = new cloudwatch.Alarm(scope, failed ? "FeedbackBackupFailed" : "FeedbackBackupMissed", {
      metric: new cloudwatch.Metric({
        namespace: "AWS/Backup",
        metricName: failed ? "NumberOfBackupJobsFailed" : "NumberOfBackupJobsCompleted",
        statistic: "Sum", period: cdk.Duration.days(1),
        dimensionsMap: { BackupVaultName: vault.backupVaultName, ResourceType: "DynamoDB" },
      }),
      threshold: 1, evaluationPeriods: failed ? 1 : 2,
      comparisonOperator: failed ? cloudwatch.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD
        : cloudwatch.ComparisonOperator.LESS_THAN_THRESHOLD,
      treatMissingData: failed ? cloudwatch.TreatMissingData.NOT_BREACHING : cloudwatch.TreatMissingData.BREACHING,
    })
    alarm.addAlarmAction(new actions.SnsAction(topic))
    alarm.addOkAction(new actions.SnsAction(topic))
  }
  new cdk.CfnOutput(scope, "FeedbackBackupVaultName", { value: vault.backupVaultName })
  new cdk.CfnOutput(scope, "FeedbackBackupPlanId", { value: plan.backupPlanId })
  new cdk.CfnOutput(scope, "FeedbackBackupRoleArn", { value: role.roleArn })
}
