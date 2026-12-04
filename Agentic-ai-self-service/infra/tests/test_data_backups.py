"""Backup scope, retention and fixture behavior from the synthesized contract."""

import aws_cdk as cdk
from aws_cdk import aws_sns as sns
from aws_cdk.assertions import Template
from stacks.platform.backups import build_data_backups
from stacks.platform.config import PlatformConfig
from stacks.platform.tables import build_tables


def _template(disposable=False):
    app = cdk.App()
    stack = cdk.Stack(app, "Recovery", env=cdk.Environment(region="us-west-2", account="123456789012"))
    cfg = PlatformConfig(
        env="dev",
        project="acf",
        removal_policy=cdk.RemovalPolicy.DESTROY,
        allow_destroy=True,
        allow_table_destroy=disposable,
    )
    tables = build_tables(stack, cfg)
    build_data_backups(stack, cfg, tables=tables, alarm_topic=sns.Topic(stack, "Alerts"))
    return Template.from_stack(stack).to_json()


def test_daily_backups_select_every_exact_table_and_retain_35_days():
    resources = _template()["Resources"]
    ids = {key for key, value in resources.items() if value["Type"] == "AWS::DynamoDB::Table"}
    selection = next(v for v in resources.values() if v["Type"] == "AWS::Backup::BackupSelection")
    selected = selection["Properties"]["BackupSelection"]["Resources"]
    assert selected == [{"Fn::GetAtt": [key, "Arn"]} for key in resources if key in ids]
    assert len(selected) == 15
    plan = next(v for v in resources.values() if v["Type"] == "AWS::Backup::BackupPlan")
    rule = plan["Properties"]["BackupPlan"]["BackupPlanRule"][0]
    assert rule["ScheduleExpression"] == "cron(0 6 * * ? *)"
    assert rule["Lifecycle"]["DeleteAfterDays"] == 35
    assert rule["StartWindowMinutes"] == 120
    assert rule["CompletionWindowMinutes"] == 360


def test_vault_key_is_rotated_and_retained_and_role_cannot_restore():
    resources = _template()["Resources"]
    vault = next(v for v in resources.values() if v["Type"] == "AWS::Backup::BackupVault")
    assert vault["DeletionPolicy"] == "RetainExceptOnCreate"
    assert vault["UpdateReplacePolicy"] == "Retain"
    key = resources[vault["Properties"]["EncryptionKeyArn"]["Fn::GetAtt"][0]]
    assert key["Properties"]["EnableKeyRotation"] is True
    assert key["UpdateReplacePolicy"] == "Retain"
    policies = [
        v["Properties"]["PolicyDocument"]
        for k, v in resources.items()
        if k.startswith("DataBackupRole") and v["Type"] == "AWS::IAM::Policy"
    ]
    assert len(policies) == 1
    for statement in policies[0]["Statement"]:
        assert not any("restore" in action.lower() for action in statement["Action"])
        assert statement["Resource"] != "*"
        if "dynamodb:CreateBackup" in statement["Action"]:
            assert len(statement["Resource"]) == 15
    role = next(v for k, v in resources.items() if k.startswith("DataBackupRole") and v["Type"] == "AWS::IAM::Role")
    assert not role["Properties"].get("ManagedPolicyArns")
    trust = role["Properties"]["AssumeRolePolicyDocument"]["Statement"][0]
    assert trust["Condition"]["StringEquals"]["aws:SourceAccount"] == "123456789012"


def test_failed_and_missing_jobs_have_actions_and_disposable_fixtures_have_no_backups():
    resources = _template()["Resources"]
    alarms = [v["Properties"] for v in resources.values() if v["Type"] == "AWS::CloudWatch::Alarm"]
    assert {alarm["MetricName"] for alarm in alarms} == {"NumberOfBackupJobsFailed", "NumberOfBackupJobsCompleted"}
    assert all(alarm["AlarmActions"] and alarm["OKActions"] for alarm in alarms)
    missed = next(a for a in alarms if a["MetricName"] == "NumberOfBackupJobsCompleted")
    assert missed["Threshold"] == 15
    assert missed["TreatMissingData"] == "breaching"
    assert missed["EvaluationPeriods"] == 2
    disposable = _template(True)["Resources"]
    assert not any(v["Type"].startswith("AWS::Backup::") for v in disposable.values())
    assert all(
        v["Properties"]["DeletionProtectionEnabled"] is False
        for v in disposable.values()
        if v["Type"] == "AWS::DynamoDB::Table"
    )
