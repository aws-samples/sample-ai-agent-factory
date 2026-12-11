"""Retained daily backups of the exact persistent platform tables.

This service role creates backups only. Restoring is an operator action using
an isolated destination and a separate, temporary restore role.
"""

from dataclasses import fields

import aws_cdk as cdk
import cdk_nag
from aws_cdk import Duration
from aws_cdk import aws_backup as backup
from aws_cdk import aws_cloudwatch as cloudwatch
from aws_cdk import aws_cloudwatch_actions as actions
from aws_cdk import aws_events as events
from aws_cdk import aws_iam as iam
from aws_cdk import aws_kms as kms
from aws_cdk import aws_sns as sns

from .config import PlatformConfig
from .tables import Tables


def build_data_backups(
    stack: cdk.Stack, cfg: PlatformConfig, *, tables: Tables, alarm_topic: sns.ITopic
) -> backup.BackupPlan | None:
    """Keep 35 daily recovery points; disposable fixtures create no backup plan."""
    if cfg.allow_table_destroy:
        return None
    all_tables = [getattr(tables, field.name) for field in fields(tables)]
    table_arns = [table.table_arn for table in all_tables]
    key = kms.Key(
        stack,
        "DataBackupKey",
        enable_key_rotation=True,
        description="Encryption of retained platform table backups",
        removal_policy=cdk.RemovalPolicy.RETAIN_ON_UPDATE_OR_DELETE,
    )
    vault = backup.BackupVault(
        stack,
        "DataBackupVault",
        encryption_key=key,
        backup_vault_name=f"{cfg.project}-{cfg.env}-data",
        removal_policy=cdk.RemovalPolicy.RETAIN_ON_UPDATE_OR_DELETE,
    )
    role = iam.Role(
        stack,
        "DataBackupRole",
        assumed_by=iam.ServicePrincipal(
            "backup.amazonaws.com",
            conditions={
                "StringEquals": {"aws:SourceAccount": stack.account},
                "ArnLike": {"aws:SourceArn": stack.format_arn(service="backup", resource="*")},
            },
        ),
    )
    role.add_to_policy(
        iam.PolicyStatement(
            actions=[
                "dynamodb:DescribeTable",
                "dynamodb:CreateBackup",
                "dynamodb:StartAwsBackupJob",
                "dynamodb:ListTagsOfResource",
            ],
            resources=table_arns,
        )
    )
    role.add_to_policy(
        iam.PolicyStatement(
            actions=["dynamodb:DescribeBackup", "dynamodb:DeleteBackup"],
            resources=[f"{arn}/backup/*" for arn in table_arns],
        )
    )
    role.add_to_policy(
        iam.PolicyStatement(
            actions=["backup:DescribeBackupVault"],
            resources=[vault.backup_vault_arn],
        )
    )
    role.add_to_policy(
        iam.PolicyStatement(
            actions=["backup:TagResource"],
            resources=[stack.format_arn(service="backup", resource="recovery-point", resource_name="*")],
            conditions={"StringEquals": {"aws:PrincipalAccount": "${aws:ResourceAccount}"}},
        )
    )
    # AWS-managed DynamoDB keys cannot be referenced by a CFN-created key ID.
    # Both alias and service conditions prevent use of any other account key.
    role.add_to_policy(
        iam.PolicyStatement(
            actions=["kms:Decrypt", "kms:GenerateDataKey", "kms:DescribeKey"],
            resources=[stack.format_arn(service="kms", resource="key", resource_name="*")],
            conditions={
                "StringEquals": {"kms:ViaService": f"dynamodb.{stack.region}.amazonaws.com"},
                "ForAnyValue:StringEquals": {"kms:ResourceAliases": "alias/aws/dynamodb"},
            },
        )
    )
    role.add_to_policy(
        iam.PolicyStatement(
            actions=["kms:Encrypt", "kms:Decrypt", "kms:GenerateDataKey", "kms:DescribeKey"],
            resources=[key.key_arn],
        )
    )
    role.add_to_policy(
        iam.PolicyStatement(
            actions=["kms:CreateGrant"],
            resources=[key.key_arn],
            conditions={"Bool": {"kms:GrantIsForAWSResource": "true"}},
        )
    )
    plan = backup.BackupPlan(
        stack,
        "DataBackupPlan",
        backup_plan_name=f"{cfg.project}-{cfg.env}-daily",
        backup_plan_rules=[
            backup.BackupPlanRule(
                rule_name="daily-retained",
                backup_vault=vault,
                schedule_expression=events.Schedule.cron(hour="6", minute="0"),
                start_window=Duration.hours(2),
                completion_window=Duration.hours(6),
                delete_after=Duration.days(35),
                recovery_point_tags={"Project": cfg.project, "Environment": cfg.env, "Purpose": "data-recovery"},
            )
        ],
    )
    plan.add_selection(
        "ExactPlatformTables",
        resources=[backup.BackupResource.from_dynamo_db_table(t) for t in all_tables],
        role=role,
        disable_default_backup_policy=True,
        allow_restores=False,
    )
    for label, metric_name, comparison, threshold, missing in (
        (
            "failed",
            "NumberOfBackupJobsFailed",
            cloudwatch.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
            1,
            cloudwatch.TreatMissingData.NOT_BREACHING,
        ),
        (
            "missed",
            "NumberOfBackupJobsCompleted",
            cloudwatch.ComparisonOperator.LESS_THAN_THRESHOLD,
            len(all_tables),
            cloudwatch.TreatMissingData.BREACHING,
        ),
    ):
        alarm = cloudwatch.Alarm(
            stack,
            f"DataBackupAlarm-{label}",
            alarm_name=f"{cfg.project}-{cfg.env}-backups-{label}",
            alarm_description="Inspect AWS Backup jobs and the data recovery runbook.",
            metric=cloudwatch.Metric(
                namespace="AWS/Backup",
                metric_name=metric_name,
                statistic="Sum",
                period=Duration.days(1),
                dimensions_map={"BackupVaultName": vault.backup_vault_name, "ResourceType": "DynamoDB"},
            ),
            threshold=threshold,
            evaluation_periods=2 if label == "missed" else 1,
            comparison_operator=comparison,
            treat_missing_data=missing,
        )
        alarm.add_alarm_action(actions.SnsAction(alarm_topic))
        alarm.add_ok_action(actions.SnsAction(alarm_topic))
    cdk_nag.NagSuppressions.add_resource_suppressions(
        role,
        [
            cdk_nag.NagPackSuppression(
                id="AwsSolutions-IAM5",
                reason="Backups are restricted to the exact15 table ARNs; only their dynamic backup IDs, "
                "this account/Region's recovery-point IDs, and its alias-conditioned DynamoDB key need wildcards.",
            )
        ],
        apply_to_children=True,
    )
    cdk.CfnOutput(stack, "DataBackupVaultName", value=vault.backup_vault_name)
    cdk.CfnOutput(stack, "DataBackupPlanId", value=plan.backup_plan_id)
    cdk.CfnOutput(stack, "DataBackupRoleArn", value=role.role_arn)
    return plan
