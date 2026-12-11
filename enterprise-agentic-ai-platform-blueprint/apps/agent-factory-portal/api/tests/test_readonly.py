# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Each role's code calls exactly the AWS operations IAM_ACTIONS.md lists for it.

The read API calls no mutating operation and does not import the action code.
The one write to a pipeline is the release approval function's.
"""

from __future__ import annotations

import ast
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = ROOT / "portal_api"
ACTIONS = PACKAGE / "actions"

# The gateway authorizer is a function of its own, with a role of its own (IAM_ACTIONS.md, section 11).
AUTHORIZER_FILE = PACKAGE / "identity" / "gateway_authorizer.py"
AUTHORIZER_OPERATIONS = {"get_secret_value": {"secretsmanager:GetSecretValue"}}
# The cost collector is a function of its own too (IAM_ACTIONS.md, section 12). These four files
# are its code and no part of the read API: they hold the only calls to AWS Cost Explorer and AWS
# Budgets, and the only write to the cost snapshot table.
COST_COLLECTOR_FILES = [
    PACKAGE / "cost" / "collector.py",
    PACKAGE / "cost" / "snapshot_writer.py",
    PACKAGE / "aws" / "costexplorer.py",
    PACKAGE / "aws" / "budgets.py",
]
# With the collector's own role, with the cost reader role of an account, and with the billing tag
# reader of the payer account.
COST_COLLECTOR_OPERATIONS = {"assume_role": {"sts:AssumeRole"}, "put_item": {"dynamodb:PutItem"}}
COST_READER_OPERATIONS = {"get_cost_and_usage": {"ce:GetCostAndUsage"}, "describe_budget": {"budgets:ViewBudget"}}
BILLING_TAG_READER_OPERATIONS = {"list_cost_allocation_tags": {"ce:ListCostAllocationTags"}}
# What the read API has of billed cost: the read of the snapshot, and pure rules.
COST_STORE_FILE = PACKAGE / "aws" / "cost_store.py"
COST_PURE_FILES = [PACKAGE / "cost" / "snapshot.py", PACKAGE / "cost" / "view.py", PACKAGE / "models" / "cost.py"]
READ_FILES = sorted(
    p
    for p in PACKAGE.rglob("*.py")
    if ACTIONS not in p.parents and p != AUTHORIZER_FILE and p not in COST_COLLECTOR_FILES
)
SHARED_ACTION_FILES = [
    ACTIONS / "engine.py",
    ACTIONS / "audit_writer.py",
    ACTIONS / "authority.py",
    ACTIONS / "app.py",
    ACTIONS / "lifecycle_rules.py",  # pure; both functions refuse a change to a retired record
    ACTIONS / "reference_rules.py",  # pure; both refuse a registration that names another tenant's resources
]
REGISTRAR_FILES = [ACTIONS / "registrar.py", ACTIONS / "registrar_flow.py", *SHARED_ACTION_FILES]
# Only the approver flow reads the audit trail (to find the submitter). Retire and review are
# served by the approver function too, and add no operation to it.
APPROVER_FILES = [
    ACTIONS / "approver.py",
    ACTIONS / "approver_flow.py",
    ACTIONS / "lifecycle_flow.py",
    PACKAGE / "aws" / "audit.py",
    *SHARED_ACTION_FILES,
]

# boto3 operation -> IAM action(s)
READ_OPERATIONS = {
    "batch_get_item": {"dynamodb:BatchGetItem"},
    "assume_role": {"sts:AssumeRole"},
    "list_registry_records": {"agent-registry:ListRegistryRecords"},
    "get_registry_record": {"agent-registry:GetRegistryRecord"},
    "list_pipeline_executions": {"codepipeline:ListPipelineExecutions"},
    "list_action_executions": {"codepipeline:ListActionExecutions"},
    "list_guardrails": {"bedrock:ListGuardrails"},
    "get_guardrail": {"bedrock:GetGuardrail"},
    "list_tags_for_resource": {"bedrock:ListTagsForResource", "bedrock-agentcore:ListTagsForResource"},
    "list_agent_runtimes": {"bedrock-agentcore:ListAgentRuntimes"},
    "get_agent_runtime": {"bedrock-agentcore:GetAgentRuntime"},
    "list_agent_runtime_versions": {"bedrock-agentcore:ListAgentRuntimeVersions"},
    "list_gateways": {"bedrock-agentcore:ListGateways"},
    "get_gateway": {"bedrock-agentcore:GetGateway"},
    "list_gateway_targets": {"bedrock-agentcore:ListGatewayTargets"},
    "get_gateway_target": {"bedrock-agentcore:GetGatewayTarget"},
    "list_policies": {"bedrock-agentcore:ListPolicies"},
    "get_policy": {"bedrock-agentcore:GetPolicy"},
    "get_resource_policy": {"bedrock-agentcore:GetResourcePolicy"},
    "describe_alarms": {"cloudwatch:DescribeAlarms"},
    "describe_alarm_history": {"cloudwatch:DescribeAlarmHistory"},
    "get_metric_data": {"cloudwatch:GetMetricData"},
    # Which decision metrics a gateway's policy engine has published (the promotion check).
    "list_metrics": {"cloudwatch:ListMetrics"},
    "start_query": {"logs:StartQuery"},
    "get_query_results": {"logs:GetQueryResults"},
    "query": {"dynamodb:Query"},
    "get_context_graph": {"cloudwatch:GetContextGraph"},
}
# The reads a cell grants on top of its reader role, and the reads of AWS Organizations. Each is a
# module of its own and a section of its own in IAM_ACTIONS.md, and is made only where it applies.
POSTURE_FILE = PACKAGE / "aws" / "posture.py"
POSTURE_OPERATIONS = {
    "list_detectors": {"guardduty:ListDetectors"},
    "get_detector": {"guardduty:GetDetector"},
    "list_findings": {"guardduty:ListFindings", "inspector2:ListFindings"},
    "get_findings": {"guardduty:GetFindings", "securityhub:GetFindings"},
    "get_findings_statistics": {"guardduty:GetFindingsStatistics"},
    "list_coverage": {"inspector2:ListCoverage"},
    "list_analyzers": {"access-analyzer:ListAnalyzers"},
    # The SDK operation ListFindingsV2 is authorized as access-analyzer:ListFindings (API reference).
    "list_findings_v2": {"access-analyzer:ListFindings"},
    "describe_configuration_recorder_status": {"config:DescribeConfigurationRecorderStatus"},
    "get_compliance_details_by_resource": {"config:GetComplianceDetailsByResource"},
}
DATA_ACCESS_FILE = PACKAGE / "aws" / "datastores.py"
DATA_ACCESS_OPERATIONS = {
    "list_role_policies": {"iam:ListRolePolicies"},
    "get_role_policy": {"iam:GetRolePolicy"},
    "list_attached_role_policies": {"iam:ListAttachedRolePolicies"},
    "get_policy": {"iam:GetPolicy"},
    "get_policy_version": {"iam:GetPolicyVersion"},
    "get_memory": {"bedrock-agentcore:GetMemory"},
    "list_tags_for_resource": {"bedrock-agentcore:ListTagsForResource", "bedrock:ListTagsForResource"},
    "get_guardrail": {"bedrock:GetGuardrail"},
    "get_bucket_tagging": {"s3:GetBucketTagging"},
}
ORGANIZATIONS_FILE = PACKAGE / "aws" / "organizations.py"
ORGANIZATIONS_OPERATIONS = {
    "list_parents": {"organizations:ListParents"},
    "list_policies_for_target": {"organizations:ListPoliciesForTarget"},
    "describe_policy": {"organizations:DescribePolicy"},
}
# Release approval: what the read API reads of a pipeline where the deployment switched it on
# (IAM_ACTIONS.md, section 1c). The release approval function makes the same three reads before it
# decides (section 15).
RELEASE_STATE_FILE = PACKAGE / "aws" / "pipeline_state.py"
RELEASE_STATE_OPERATIONS = {
    "get_pipeline_state": {"codepipeline:GetPipelineState"},
    "list_action_executions": {"codepipeline:ListActionExecutions"},
    # The declaration, while a production approval waits: whether the pipeline takes that approval
    # only with a release receipt (REL-05).
    "get_pipeline": {"codepipeline:GetPipeline"},
}
OPT_IN_FILES = (POSTURE_FILE, DATA_ACCESS_FILE, ORGANIZATIONS_FILE, RELEASE_STATE_FILE)
OPT_IN_OPERATIONS = (POSTURE_OPERATIONS, DATA_ACCESS_OPERATIONS, ORGANIZATIONS_OPERATIONS, RELEASE_STATE_OPERATIONS)
# What the read API calls without any opt-in: every file of it but those three.
BASE_READ_FILES = [path for path in READ_FILES if path not in OPT_IN_FILES]
REGISTRAR_OPERATIONS = {
    "list_registry_records": {"agent-registry:ListRegistryRecords"},
    "get_registry_record": {"agent-registry:GetRegistryRecord"},
    "create_registry_record": {"agent-registry:CreateRegistryRecord"},
    "update_registry_record": {"agent-registry:UpdateRegistryRecord"},
    "submit_registry_record_for_approval": {"agent-registry:SubmitRegistryRecordForApproval"},
    "delete_registry_record": {"agent-registry:DeleteRegistryRecord"},
    "put_item": {"dynamodb:PutItem"},
}
APPROVER_OPERATIONS = {
    "get_registry_record": {"agent-registry:GetRegistryRecord"},
    "update_registry_record_status": {"agent-registry:UpdateRegistryRecordStatus"},
    "query": {"dynamodb:Query"},
    "put_item": {"dynamodb:PutItem"},
}

CONTAINMENT_FILES = [
    ACTIONS / "containment.py",
    ACTIONS / "containment_flow.py",
    ACTIONS / "containment_rules.py",
    ACTIONS / "sweep_queue.py",  # the contain leaves messages for the sweeper
    ACTIONS / "audit_writer.py",
    PACKAGE / "aws" / "audit.py",
    PACKAGE / "aws" / "logs.py",
    PACKAGE / "aws" / "session.py",
    PACKAGE / "containment_policy.py",
]
# With the function's own role, and with the cell's containment role.
CONTAINMENT_FUNCTION_OPERATIONS = {
    "assume_role": {"sts:AssumeRole"},
    "get_registry_record": {"agent-registry:GetRegistryRecord"},
    "query": {"dynamodb:Query"},
    "put_item": {"dynamodb:PutItem"},
    "send_message": {"sqs:SendMessage"},
}
# The sweeper function runs under the containment function's role and uses a part of the above.
SWEEPER_FILE = ACTIONS / "sweeper.py"
SWEEPER_USES_OF_CONTAINMENT = {"get_policy", "discover_sessions", "stop_session", "SessionStop", "Session"}
CONTAINMENT_CELL_OPERATIONS = {
    "get_resource_policy": {"bedrock-agentcore:GetResourcePolicy"},
    "put_resource_policy": {"bedrock-agentcore:PutResourcePolicy"},
    "delete_resource_policy": {"bedrock-agentcore:DeleteResourcePolicy"},
    "stop_runtime_session": {"bedrock-agentcore:StopRuntimeSession"},
    "list_agent_runtime_endpoints": {"bedrock-agentcore:ListAgentRuntimeEndpoints"},
    # In an account that several tenants share: the Runtime's own tenant-id tag.
    "list_tags_for_resource": {"bedrock-agentcore:ListTagsForResource"},
    "start_query": {"logs:StartQuery"},
    "get_query_results": {"logs:GetQueryResults"},
    "describe_log_streams": {"logs:DescribeLogStreams"},
}

# The release approval function: its one write, its flow, the two reads of the pipeline, the audit
# trail, and the pure rules it shares with the read API.
RELEASE_WRITE_FILE = ACTIONS / "release.py"
RELEASE_RULES_FILE = PACKAGE / "release.py"
RELEASE_FILES = [
    RELEASE_WRITE_FILE,
    ACTIONS / "release_flow.py",
    ACTIONS / "audit_writer.py",
    PACKAGE / "aws" / "audit.py",
    RELEASE_STATE_FILE,
    RELEASE_RULES_FILE,
]
RELEASE_APPROVER_OPERATIONS = {
    "get_pipeline_state": {"codepipeline:GetPipelineState"},
    "list_action_executions": {"codepipeline:ListActionExecutions"},
    "get_pipeline": {"codepipeline:GetPipeline"},
    "put_approval_result": {"codepipeline:PutApprovalResult"},
    "query": {"dynamodb:Query"},
    "put_item": {"dynamodb:PutItem"},
}

# The two functions of change proposals run one flow, each half under a role of its own. Their
# code: the flow, the reads a rule rests on, the audit writer and reader, the reads of a
# proposal's items, the pure rules they share with the read API, the registry reads and the
# place a role is assumed.
PROPOSAL_FLOW_FILE = ACTIONS / "proposal_flow.py"
PROPOSAL_CHECKS_FILE = ACTIONS / "proposal_checks.py"
PROPOSAL_RULES_FILE = PACKAGE / "proposals.py"
PROPOSAL_STORE_FILE = PACKAGE / "aws" / "proposal_store.py"
PROPOSAL_FILES = [
    PROPOSAL_FLOW_FILE,
    PROPOSAL_CHECKS_FILE,
    ACTIONS / "audit_writer.py",
    PACKAGE / "aws" / "audit.py",
    PROPOSAL_STORE_FILE,
    PROPOSAL_RULES_FILE,
    PACKAGE / "aws" / "registry.py",
    PACKAGE / "aws" / "session.py",
]
# With either function's own role (IAM_ACTIONS.md, sections 16 and 17): the same five.
PROPOSAL_FUNCTION_OPERATIONS = {
    "assume_role": {"sts:AssumeRole"},
    "list_registry_records": {"agent-registry:ListRegistryRecords"},
    "get_registry_record": {"agent-registry:GetRegistryRecord"},
    "query": {"dynamodb:Query"},
    "put_item": {"dynamodb:PutItem"},
}
# With the reader role of a cell that lets the two functions in (section 2c): a part of what
# that role holds for the read API, and nothing it does not hold.
PROPOSAL_CELL_OPERATIONS = {
    "list_gateways": {"bedrock-agentcore:ListGateways"},
    "get_gateway": {"bedrock-agentcore:GetGateway"},
    "list_gateway_targets": {"bedrock-agentcore:ListGatewayTargets"},
    "get_gateway_target": {"bedrock-agentcore:GetGatewayTarget"},
    "list_tags_for_resource": {"bedrock-agentcore:ListTagsForResource"},
    "list_metrics": {"cloudwatch:ListMetrics"},
    "get_metric_data": {"cloudwatch:GetMetricData"},
}

MUTATING = re.compile(
    r"^(create|update|delete|put|tag|untag|start|stop|submit|invoke|attach|detach|register|deregister|"
    r"associate|disassociate|set|modify|remove|add|enable|disable|cancel|approve|reject|batch|transact)_"
)
# start_query starts a read-only Logs Insights query.
READ_ONLY_EXCEPTIONS = {"start_query", "batch_get_item"}
CALL = re.compile(r"\bclient\.([a-z0-9_]+)\(")
PAGINATED = re.compile(r"""(?:paginate\(\s*[a-z_.()"\s]*?,|get_paginator\()\s*"([a-z0-9_]+)\"""")
OTHER_CALL = re.compile(r"\.(assume_role)\(")


def operations_in(text: str) -> set[str]:
    """The SDK operations a piece of source calls."""
    found = {m for m in CALL.findall(text) if m != "get_paginator"}
    return found | set(PAGINATED.findall(text)) | set(OTHER_CALL.findall(text))


def operations(files: list[Path]) -> set[str]:
    found: set[str] = set()
    for path in files:
        found |= operations_in(path.read_text())
    return found


def function_source(path: Path, name: str) -> str:
    """The source of one module-level function, with everything nested in it."""
    return path.read_text().split(f"\ndef {name}(", 1)[1].split("\ndef ", 1)[0]


def documented(section: str) -> set[str]:
    """IAM actions in the table rows of one numbered section of IAM_ACTIONS.md."""
    text = (ROOT / "IAM_ACTIONS.md").read_text()
    body = re.split(r"^## \d+[a-z]?\. ", text, flags=re.M)
    match = next(part for part in body if part.startswith(section))
    rows = [line for line in match.splitlines() if line.startswith("| `")]
    return {action for row in rows for action in re.findall(r"`([a-z0-9-]+:[A-Za-z0-9]+)`", row.split("|")[1])}


def actions_of(mapping: dict[str, set[str]]) -> set[str]:
    return {action for actions in mapping.values() for action in actions}


def test_read_api_calls_only_its_allow_listed_operations():
    assert operations(BASE_READ_FILES) == set(READ_OPERATIONS)
    # Twin: with the three modules a cell or a shared account opts in to, it calls theirs too, and no other.
    everything = set(READ_OPERATIONS).union(*OPT_IN_OPERATIONS)
    assert operations(READ_FILES) == everything and everything > set(READ_OPERATIONS)


def test_read_api_calls_no_mutating_operation():
    mutating = {op for op in operations(READ_FILES) if MUTATING.match(op)} - READ_ONLY_EXCEPTIONS
    assert mutating == set()
    # Twin: the pattern is not blind to an operation whose name ends with a digit or names a batch.
    assert CALL.findall("client.list_findings_v2(") == ["list_findings_v2"]
    assert MUTATING.match("batch_update_findings") and MUTATING.match("archive_findings") is None
    assert not {op for op in operations(READ_FILES) if op.startswith(("archive_", "unarchive_", "accept_", "apply_"))}


def test_each_opt_in_calls_exactly_the_operations_its_section_lists():
    """The posture, data-access, Organizations and release approval reads: one module and one section each."""
    for path, mapping, section in (
        (POSTURE_FILE, POSTURE_OPERATIONS, "Posture reads"),
        (DATA_ACCESS_FILE, DATA_ACCESS_OPERATIONS, "Data-access reads"),
        (ORGANIZATIONS_FILE, ORGANIZATIONS_OPERATIONS, "Organizations reads"),
        (RELEASE_STATE_FILE, RELEASE_STATE_OPERATIONS, "Release approval read"),
    ):
        assert operations([path]) == set(mapping), path.name
        assert documented(section) == actions_of(mapping), section
        for action in documented(section):
            assert action.split(":")[1].startswith(("List", "Get", "Describe")), action
    # The sizes of the two policies a cell attaches, and of the two statements of the read role. The
    # last counts the three reads of release approval: the state, the action executions, and since
    # REL-05 the declaration.
    assert [len(actions_of(mapping)) for mapping in OPT_IN_OPERATIONS] == [12, 10, 3, 3]
    # No other module of the read API calls a security service, IAM, Amazon S3 or AWS Organizations:
    # what is not opted in to is not called.
    for mapping in OPT_IN_OPERATIONS:
        elsewhere = set(mapping) - set(READ_OPERATIONS)
        assert not operations(BASE_READ_FILES) & elsewhere
    # And the pure rules beside them call nothing at all.
    pure = [PACKAGE / name for name in ("posture.py", "data_reach.py", "tenant_guard.py", "risk.py")]
    assert operations(pure) == set()
    for path in pure:
        text = path.read_text()
        assert "boto" not in text and "client" not in text.replace("ClientError", ""), path.name


def test_the_posture_and_data_access_reads_change_nothing_and_read_nothing_inside_a_store():
    found = operations(list(OPT_IN_FILES))
    assert not {op for op in found if MUTATING.match(op)}
    # No finding is archived or suppressed, no service is enabled, nothing is tagged.
    assert not found & {
        "archive_findings",
        "unarchive_findings",
        "update_findings_feedback",
        "batch_update_findings",
        "create_detector",
        "update_detector",
        "enable_security_hub",
        "enable",
        "create_analyzer",
        "start_configuration_recorder",
        "put_bucket_tagging",
        "tag_resource",
    }
    # Nothing inside a store is read: no object, no document, no memory event, no secret value.
    assert not found & {
        "get_object",
        "list_objects_v2",
        "retrieve",
        "retrieve_and_generate",
        "list_events",
        "get_event",
        "retrieve_memory_records",
        "get_secret_value",
        "get_item",
        "query",
        "scan",
    }
    # And no policy simulator is asked: what is reported is read from the documents.
    assert not {op for op in found if op.startswith("simulate_")}


def test_registrar_calls_only_its_allow_listed_operations():
    assert operations(REGISTRAR_FILES) == set(REGISTRAR_OPERATIONS)
    assert "update_registry_record_status" not in operations(REGISTRAR_FILES)


def test_approver_calls_only_its_allow_listed_operations():
    found = operations(APPROVER_FILES)
    assert found == set(APPROVER_OPERATIONS)
    assert not found & {
        "create_registry_record",
        "update_registry_record",
        "delete_registry_record",
        "submit_registry_record_for_approval",
    }


def test_retire_and_review_add_no_operation_to_any_role():
    """Wave 2 needs no new IAM action: the lifecycle code calls nothing of its own."""
    lifecycle = [ACTIONS / "lifecycle_flow.py", ACTIONS / "lifecycle_rules.py", PACKAGE / "reviews.py"]
    assert operations(lifecycle) == set()
    # The evidence document is assembled without any call, from what the read API already reads.
    assert operations([PACKAGE / "evidence.py", PACKAGE / "models" / "evidence.py"]) == set()
    # Every action file belongs to a role's list, so none escapes the checks above.
    listed = {*REGISTRAR_FILES, *APPROVER_FILES, *CONTAINMENT_FILES, SWEEPER_FILE, *RELEASE_FILES, *PROPOSAL_FILES}
    assert {p for p in ACTIONS.glob("*.py") if p.name != "__init__.py"} <= listed


def test_the_lifecycle_rules_are_pure():
    for path in (ACTIONS / "lifecycle_rules.py", PACKAGE / "reviews.py", PACKAGE / "evidence.py"):
        text = path.read_text()
        assert "boto" not in text and "client" not in text.replace("ClientError", ""), path.name


def test_containment_calls_only_its_allow_listed_operations():
    found = operations(CONTAINMENT_FILES)
    assert found == set(CONTAINMENT_FUNCTION_OPERATIONS) | set(CONTAINMENT_CELL_OPERATIONS)
    # It never changes a registry record, and never invokes or deletes a Runtime.
    assert not found & set(REGISTRAR_OPERATIONS) - {"get_registry_record", "put_item"}
    assert not {op for op in found if op.startswith(("invoke_", "delete_agent", "update_agent", "create_"))}
    # It reads the names of log streams, never a log event.
    assert not found & {"get_log_events", "filter_log_events", "get_log_record"}


def test_the_release_approver_answers_an_approval_and_calls_nothing_else():
    """Its role holds two reads of a pipeline, the answer to an approval and the audit table. Its code calls no more."""
    found = operations(RELEASE_FILES)
    assert found == set(RELEASE_APPROVER_OPERATIONS)
    assert documented("Release approver role") == actions_of(RELEASE_APPROVER_OPERATIONS)
    # One write to a pipeline exists in the whole package, and one file makes it.
    everything = sorted(PACKAGE.rglob("*.py"))
    assert operations([RELEASE_WRITE_FILE]) == {"put_approval_result"}
    assert "put_approval_result" not in operations([path for path in everything if path != RELEASE_WRITE_FILE])
    # Nothing starts, stops, retries, rolls back or changes a pipeline, or switches a transition.
    assert not operations(everything) & {
        "start_pipeline_execution",
        "stop_pipeline_execution",
        "retry_stage_execution",
        "rollback_stage",
        "override_stage_condition",
        "update_pipeline",
        "delete_pipeline",
        "create_pipeline",
        "enable_stage_transition",
        "disable_stage_transition",
        "put_action_revision",
    }
    # It reads no registry and no cell: it decides on its configuration and on the pipeline.
    flow = (ACTIONS / "release_flow.py").read_text()
    assert "registry" not in flow.replace("no registry", "") and "assume" not in flow and "AwsClients" not in flow
    assert not found & set(REGISTRAR_OPERATIONS) - {"put_item"}
    assert "assume_role" not in found and not {op for op in found if op.startswith("get_secret")}
    # The rules it shares with the read API are pure.
    rules = RELEASE_RULES_FILE.read_text()
    assert operations([RELEASE_RULES_FILE]) == set()
    assert "boto" not in rules and "client" not in rules.replace("ClientError", "")
    # Its history is written through the audit writer and nowhere else.
    assert set(re.findall(r"\baudit_writer\.([A-Za-z_]+)", flow)) == {
        "put_event",
        "mark_once",
        "now_stamp",
        "new_request_id",
        "new_event_id",
    }
    assert "audit_reader.release_key(" in flow and "containment_key" not in flow and "record_key" not in flow


def _imported(path: Path) -> set[str]:
    """Every module a file imports, by its dotted name."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.ImportFrom):
            found.add(node.module or "")
        elif isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names}
    return found


def test_the_two_proposal_functions_record_and_read_and_change_nothing_that_is_deployed():
    """Each role holds two registry reads, a role to assume, and the audit table. The code calls no more."""
    found = operations(PROPOSAL_FILES)
    assert found == set(PROPOSAL_FUNCTION_OPERATIONS)
    for section in ("Proposer role", "Change approver role"):
        assert documented(section) == actions_of(PROPOSAL_FUNCTION_OPERATIONS), section
    # In a cell they call two readers of the read API, and of the registry one. Nothing else of them.
    checks = PROPOSAL_CHECKS_FILE.read_text()
    assert set(re.findall(r"\bagentcore\.([a-z_]+)\(", checks)) == {"list_gateways"}
    assert "agentcore.list_gateways(client, strict=True)" in checks  # a gateway left out would read as absent
    assert set(re.findall(r"\bcloudwatch\.([a-z_]+)\(", checks)) == {"policy_decision_metrics"}
    assert set(re.findall(r"\bregistry\.([a-z_]+)\(", checks)) == {"list_records"}
    assert operations([PROPOSAL_CHECKS_FILE, PROPOSAL_FLOW_FILE, PROPOSAL_RULES_FILE]) == set()
    # What those two readers call is what section 2c lists, and the cell's reader role holds all of it.
    gateways = function_source(PACKAGE / "aws" / "agentcore.py", "list_gateways")
    metrics = "".join(
        function_source(PACKAGE / "aws" / "cloudwatch.py", name)
        for name in ("policy_decision_metrics", "get_metric_data")
    )
    assert operations_in(gateways) | operations_in(metrics) == set(PROPOSAL_CELL_OPERATIONS)
    assert documented("Proposal checks") == actions_of(PROPOSAL_CELL_OPERATIONS)
    assert documented("Proposal checks") < documented("Cell reader role")
    for action in documented("Proposal checks"):
        assert action.split(":")[1].startswith(("List", "Get")), action
    # Neither function writes anything but the audit table: no registry record, no resource policy,
    # no answer to a pipeline, no queue message.
    assert not found & (set(REGISTRAR_OPERATIONS) - {"list_registry_records", "get_registry_record", "put_item"})
    assert not found & {"update_registry_record_status", "put_approval_result", "put_resource_policy", "send_message"}
    assert {op for op in found if MUTATING.match(op)} == {"put_item"}
    # Descriptor only: no credential of a repository, and no way to call one. No file of the two
    # functions' own code reads a secret or imports anything that opens a connection.
    assert not {op for op in found if "secret" in op}
    for section in ("Proposer role", "Change approver role", "Proposal checks"):
        assert not {a for a in documented(section) if a.startswith(("secretsmanager:", "kms:", "codepipeline:"))}
    network = {
        "urllib",
        "urllib.request",
        "http",
        "http.client",
        "socket",
        "ssl",
        "requests",
        "httpx",
        "jwt",
        "subprocess",
    }
    for path in (PROPOSAL_FLOW_FILE, PROPOSAL_CHECKS_FILE, PROPOSAL_RULES_FILE, PROPOSAL_STORE_FILE):
        assert not _imported(path) & network, path.name
    # The rules the two functions share with the read API are pure.
    rules = PROPOSAL_RULES_FILE.read_text()
    assert "boto" not in rules and "client" not in rules.replace("ClientError", "")
    # A Workstream's history is written through the audit writer and nowhere else, and each half
    # into its own partition: what was proposed, and what was decided.
    flow = PROPOSAL_FLOW_FILE.read_text()
    assert set(re.findall(r"\baudit_writer\.([A-Za-z_]+)", flow)) == {
        "put_event",
        "put_once",
        "mark_once",
        "now_stamp",
        "new_request_id",
        "new_event_id",
    }
    assert "client.put_item" not in flow and "put_item" not in checks
    partition = flow.split("def partition(self)", 1)[1].split("@property", 1)[0]
    assert "if self.action in proposals.PROPOSER_ACTIONS:" in partition
    assert partition.index("proposal_requests_key(") < partition.index("proposals_key(")
    assert "record_key" not in flow and "containment_key" not in flow and "release_key" not in flow
    # The read API reads proposals and writes none: its files hold no write of any kind.
    assert PROPOSAL_STORE_FILE in READ_FILES and PROPOSAL_RULES_FILE in READ_FILES
    assert operations([PROPOSAL_STORE_FILE]) == set()  # it reads through the audit reader's bounded reads
    store = PROPOSAL_STORE_FILE.read_text()
    assert set(re.findall(r"\baudit\.(read_[a-z_]+)\(", store)) == {"read_item", "read_items", "read_back"}


def test_the_read_api_never_takes_the_token_of_an_approval():
    """The state of a pipeline holds the token of an approval that waits. The read API drops it where it reads it."""
    assert RELEASE_STATE_FILE in READ_FILES and RELEASE_RULES_FILE in READ_FILES
    for path in READ_FILES:
        if path in (RELEASE_STATE_FILE, RELEASE_RULES_FILE):
            continue
        text = path.read_text()
        # The two names through which a token leaves the answer of the pipeline service.
        assert "read_for_decision" not in text and "approval_token" not in text, path.name
        assert "get_pipeline_state" not in text, path.name
    service = (PACKAGE / "service.py").read_text()
    # Its other read of a pipeline is the action executions of the execution that waits, which hold no token.
    assert service.count("pipeline_state.read(") == 1 and service.count("pipeline_state.action_runs(") == 1
    assert "pipeline_state.gate_run(" not in service  # the gate is taken from that one list, not asked for again
    # Twin: the function that decides does ask for it, in one place.
    flow = (ACTIONS / "release_flow.py").read_text()
    assert flow.count("pipeline_state.read_for_decision(") == 1
    # And of the answer it reads, the reader keeps nothing that holds one.
    reader = RELEASE_STATE_FILE.read_text().split("def read(", 1)[1].split("\ndef ", 1)[0]
    code = reader.split('"""')[2].strip()  # what follows its one-line description
    assert code == "return release.approval_state(client.get_pipeline_state(name=pipeline_name))"


def test_the_sweeper_only_reads_the_policy_and_stops_sessions():
    """Its roles hold only what a sweep does, and its code reaches for nothing more than they hold."""
    source = SWEEPER_FILE.read_text()
    # It makes no SDK call of its own: everything goes through the containment module and the audit writer.
    assert operations([SWEEPER_FILE]) == set()
    used = set(re.findall(r"\bcontainment\.([A-Za-z_]+)", source))
    assert used == SWEEPER_USES_OF_CONTAINMENT
    # So it can never write or delete a resource policy, read the registry, or send a queue message.
    assert not used & {"put_policy", "delete_policy", "get_record", "stop_sessions"}
    assert "sweep_queue" not in source and "query_events" not in source and "query_items" not in source
    # Of the audit table it uses three things: the history read back to the contain a message
    # names, the claim of the sweep, and the sweep's one event. It writes the last two into its
    # own partition for the Runtime, never into the Runtime's containment partition, which its
    # role may not write. Who holds a containment is the history's to say (``audit.History``):
    # the sweeper never works that out from events itself.
    assert set(re.findall(r"\baudit_reader\.([A-Za-z_]+)", source)) == {
        "read_for_sweep",
        "History",
        "sweep_key",
        "OTHER_PREFIX",
    }
    assert "prefix=audit_reader.OTHER_PREFIX" in source and "EVENT_PREFIX" not in source
    assert set(re.findall(r"\baudit_writer\.([A-Za-z_]+)", source)) == {"claim_sweep", "put_event", "now_stamp"}
    assert source.count("sweep_key(") == 1  # the one place a key is made: the sweep's own event
    assert "containment_key" not in source  # it makes no key of the partition that names the holder
    writer = (ACTIONS / "audit_writer.py").read_text()
    claim = writer.split("def claim_sweep", 1)[1].split("\ndef ", 1)[0]
    assert "audit.sweep_key(runtime_arn)" in claim and "containment_key" not in claim
    # In a cell it assumes its own role. The containment role is named once, to know that the cell
    # opted in, and is never handed to the client factory.
    assert source.count("containment_role_arn") == 1 and "if c.containment_role_arn]" in source
    assert "role_arn = cell.sweep_role_arn" in source and source.count("self.clients.assumed(") == 1
    # The queue send is the containment function's, and its one operation is documented for that role.
    assert operations([ACTIONS / "sweep_queue.py"]) == {"send_message"}
    assert "sqs:SendMessage" in documented("Containment function role")
    section = (ROOT / "IAM_ACTIONS.md").read_text().split("## 7. Sweeper function", 1)[1].split("\n## ", 1)[0]
    for needed in ("sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes", "sweep_handler.handler"):
        assert needed in section, needed


def sweeper_tables() -> tuple[set[str], set[str]]:
    """The actions in the two tables of section 7: the sweeper function's role, and the cell's sweep role."""
    section = (ROOT / "IAM_ACTIONS.md").read_text().split("## 7. Sweeper function", 1)[1].split("\n## ", 1)[0]
    _, function_role, cell_role = section.split("\n### ", 2)
    assert function_role.startswith("The sweeper function role") and cell_role.startswith("The cell sweep role")
    cell_role = cell_role.split("**The session policy is a second layer.**", 1)[0]

    def actions(text: str) -> set[str]:
        rows = [line for line in text.splitlines() if line.startswith("| `")]
        return {action for row in rows for action in re.findall(r"`([a-z-]+:[A-Za-z]+)`", row.split("|")[1])}

    return actions(function_role), actions(cell_role)


def test_the_sweepers_two_roles_are_documented_as_the_code_uses_them():
    from portal_api.actions import sweeper

    function_role, cell_role = sweeper_tables()
    # The cell's sweep role: exactly what a sweep does there, which is also all its session policy allows.
    assert cell_role == {*sweeper.SWEEP_ACTIONS, *sweeper.SWEEP_SPANS_ACTIONS}
    assert function_role == {
        "sts:AssumeRole",
        "dynamodb:Query",
        "dynamodb:PutItem",
        "sqs:ReceiveMessage",
        "sqs:DeleteMessage",
        "sqs:GetQueueAttributes",
    }
    # What neither holds, and the containment roles do.
    containment_function = documented("Containment function role")
    containment_cell = documented("Cell containment role")
    writes = {"bedrock-agentcore:PutResourcePolicy", "bedrock-agentcore:DeleteResourcePolicy"}
    assert writes <= containment_cell and not writes & cell_role
    assert "bedrock-agentcore:ListTagsForResource" in containment_cell - cell_role
    assert cell_role < containment_cell  # the sweep role is a strict part of the containment role
    assert "sqs:SendMessage" in containment_function - function_role
    assert "agent-registry:GetRegistryRecord" in containment_function - function_role
    # The queue is split: the one sends, the other takes.
    assert not {a for a in containment_function if a.startswith("sqs:")} & function_role


def test_only_the_containment_code_changes_a_resource_policy():
    writers = {"put_resource_policy", "delete_resource_policy", "stop_runtime_session"}
    for files in (READ_FILES, REGISTRAR_FILES, APPROVER_FILES):
        assert not operations([f for f in files if f not in CONTAINMENT_FILES or f in READ_FILES]) & writers


def test_no_action_code_can_rewrite_the_audit_trail():
    everything = operations(sorted(PACKAGE.rglob("*.py")))
    assert not everything & {"update_item", "delete_item", "batch_write_item", "transact_write_items", "delete_table"}
    writer = (ACTIONS / "audit_writer.py").read_text()
    assert 'ConditionExpression="attribute_not_exists(pk)"' in writer


def test_iam_actions_document_matches_the_code_per_role():
    read_platform = documented("Read role")
    cell_reader = documented("Cell reader role")
    assert read_platform | cell_reader == actions_of(READ_OPERATIONS)
    # Without an opt-in neither role holds an action of a security service, of IAM, of Amazon S3
    # or of AWS Organizations.
    services = {action.split(":")[0] for action in read_platform | cell_reader}
    assert not services & {"guardduty", "securityhub", "inspector2", "access-analyzer", "config", "iam", "s3"}
    assert "organizations" not in services
    in_cells_only = {a for a in read_platform if a.startswith(("bedrock-agentcore:", "cloudwatch:", "logs:"))}
    assert in_cells_only == {"cloudwatch:GetContextGraph"}  # the only CloudWatch read made in the platform account
    assert {a.split(":")[0] for a in cell_reader} == {"bedrock-agentcore", "cloudwatch", "logs"}
    assert documented("Registrar role") == actions_of(REGISTRAR_OPERATIONS)
    assert documented("Approver role") == actions_of(APPROVER_OPERATIONS)
    assert documented("Containment function role") == actions_of(CONTAINMENT_FUNCTION_OPERATIONS)
    assert documented("Cell containment role") == actions_of(CONTAINMENT_CELL_OPERATIONS)
    assert documented("Release approver role") == actions_of(RELEASE_APPROVER_OPERATIONS)
    assert documented("Proposer role") == actions_of(PROPOSAL_FUNCTION_OPERATIONS)
    assert documented("Change approver role") == actions_of(PROPOSAL_FUNCTION_OPERATIONS)
    # The read role holds no answer to an approval, with release approval or without.
    for section in ("Read role", "Release approval read"):
        assert "codepipeline:PutApprovalResult" not in documented(section)


def test_the_gateway_authorizer_reads_the_origin_secret_and_calls_nothing_else():
    assert operations([AUTHORIZER_FILE]) == set(AUTHORIZER_OPERATIONS)
    assert documented("Gateway authorizer role") == actions_of(AUTHORIZER_OPERATIONS)
    # No other role's code reads a secret, and no other role is documented with a Secrets Manager action.
    others = sorted(p for p in PACKAGE.rglob("*.py") if p != AUTHORIZER_FILE)
    assert "get_secret_value" not in operations(others)
    for section in (
        "Read role",
        "Cell reader role",
        "Registrar role",
        "Approver role",
        "Containment function role",
        "Cell containment role",
        "Release approver role",
        "Proposer role",
        "Change approver role",
    ):
        assert not {a for a in documented(section) if a.startswith("secretsmanager:")}, section
    # It assumes no role and reads nothing of a cell, a registry or the audit table.
    source = AUTHORIZER_FILE.read_text()
    assert "assume_role" not in source and "portal_api.aws" not in source and "portal_api.actions" not in source


def _is_module(name: str) -> bool:
    """Whether a dotted name is a module or a package of this bundle, and not a name inside one."""
    path = ROOT.joinpath(*name.split("."))
    return path.with_suffix(".py").is_file() or (path / "__init__.py").is_file()


def test_the_cost_collector_calls_what_its_three_roles_hold_and_the_read_api_none_of_it():
    """Billed cost: one function asks AWS Cost Explorer and AWS Budgets, and it is not the read API."""
    session = PACKAGE / "aws" / "session.py"  # where a role is assumed, for every function
    found = operations([*COST_COLLECTOR_FILES, session])
    assert found == {*COST_COLLECTOR_OPERATIONS, *COST_READER_OPERATIONS, *BILLING_TAG_READER_OPERATIONS}
    assert documented("Cost collector role") == actions_of(COST_COLLECTOR_OPERATIONS)
    assert documented("Cost reader role") == actions_of(COST_READER_OPERATIONS)
    assert documented("Billing tag reader role") == actions_of(BILLING_TAG_READER_OPERATIONS)
    # Each module asks its own service and no other: the list of an account's budgets is never asked for.
    assert operations([PACKAGE / "aws" / "costexplorer.py"]) == {"get_cost_and_usage", "list_cost_allocation_tags"}
    assert operations([PACKAGE / "aws" / "budgets.py"]) == {"describe_budget"}
    assert operations([PACKAGE / "cost" / "snapshot_writer.py"]) == {"put_item"}
    assert operations([PACKAGE / "cost" / "collector.py"]) == set()  # it goes through those three
    # Every billing action is a read, and the collector's one write is of the snapshot table.
    for action in actions_of(COST_READER_OPERATIONS) | actions_of(BILLING_TAG_READER_OPERATIONS):
        assert action.split(":")[1].startswith(("Get", "List", "View")), action
    billing = set(COST_READER_OPERATIONS) | set(BILLING_TAG_READER_OPERATIONS)
    assert not {op for op in billing if MUTATING.match(op)}
    assert not found & {"update_cost_allocation_tags_status", "start_cost_allocation_tag_backfill", "describe_budgets"}
    assert not found & {"create_budget", "update_budget", "delete_budget", "get_tags", "get_cost_forecast"}
    # The read API holds none of it: no file of it calls either service, puts an item or imports a
    # collector module. What it has is one read of the snapshot table, and pure rules.
    assert not operations(READ_FILES) & (billing | {"put_item"})
    assert not set(READ_FILES) & set(COST_COLLECTOR_FILES) and all(path.is_file() for path in COST_COLLECTOR_FILES)
    assert operations([COST_STORE_FILE]) == {"query"} and COST_STORE_FILE in READ_FILES
    assert documented("Cost snapshot read") == {"dynamodb:Query"}
    assert operations(COST_PURE_FILES) == set()
    for path in COST_PURE_FILES:
        text = path.read_text()
        assert "boto" not in text and "client" not in text.replace("ClientError", ""), path.name
    # No other role's code calls a billing operation either.
    others = [*REGISTRAR_FILES, *APPROVER_FILES, *CONTAINMENT_FILES, SWEEPER_FILE, AUTHORIZER_FILE, *RELEASE_FILES]
    others += PROPOSAL_FILES
    assert not operations(others) & billing
    # The collector reads no cell, no registry and no audit event, and is no part of the service:
    # its four files import the snapshot, the client factory, the settings and each other, and no
    # other module of the package.
    allowed = {
        "portal_api.aws",
        "portal_api.aws.budgets",
        "portal_api.aws.costexplorer",
        "portal_api.aws.parallel",
        "portal_api.aws.session",
        "portal_api.config",
        "portal_api.cost",
        "portal_api.cost.snapshot",
        "portal_api.cost.snapshot_writer",
    }
    for path in COST_COLLECTOR_FILES:
        imported = set()
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("portal_api"):
                imported |= {node.module, *(f"{node.module}.{alias.name}" for alias in node.names)}
            elif isinstance(node, ast.Import):
                imported |= {alias.name for alias in node.names if alias.name.startswith("portal_api")}
        modules = {name for name in imported if _is_module(name)}
        assert modules and modules <= allowed, (path.name, sorted(modules - allowed))
    # Twin: the audit reader and the service are modules this check would name.
    assert _is_module("portal_api.aws.audit") and _is_module("portal_api.service")
    assert not _is_module("portal_api.cost.snapshot.ACTIVE")


def test_read_role_document_has_no_mutating_action():
    sections = (
        "Read role",
        "Cell reader role",
        "Organizations reads",
        "Posture reads",
        "Data-access reads",
        "Release approval read",
        "Cost snapshot read",
        "Cost reader role",
        "Billing tag reader role",
    )
    for action in set().union(*(documented(section) for section in sections)):
        name = action.split(":")[1]
        # ``budgets:ViewBudget`` is the action that authorizes the read of a budget (DescribeBudget).
        assert name.startswith(("List", "Get", "Describe", "Query", "AssumeRole", "View")) or action in {
            "logs:StartQuery",
            "dynamodb:BatchGetItem",
        }, action


def test_read_routes_register_get_only():
    from portal_api.app import create_app

    methods: set[str] = set()

    def walk(routes):
        for route in routes:
            methods.update(getattr(route, "methods", None) or set())
            inner = getattr(route, "routes", None) or getattr(getattr(route, "router", None), "routes", None)
            if inner:
                walk(inner)

    walk(create_app().routes)
    assert methods <= {"GET", "HEAD"}


def test_read_handler_does_not_import_the_action_code():
    script = (
        "import sys, handler\n"
        "loaded = sorted(m for m in sys.modules if m.startswith('portal_api.actions'))\n"
        "assert not loaded, loaded\n"
        # Nor the code that answers an approval: the read API can decide no release.
        "assert 'portal_api.release' in sys.modules and 'portal_api.aws.pipeline_state' in sys.modules\n"
        # Nor the cost collector's: the read API can ask AWS Cost Explorer nothing.
        "collector = ('portal_api.cost.collector', 'portal_api.cost.snapshot_writer', "
        "'portal_api.aws.costexplorer', 'portal_api.aws.budgets')\n"
        "assert not [m for m in sys.modules if m in collector]\n"
        "print('ok')\n"
    )
    result = subprocess.run([sys.executable, "-c", script], cwd=ROOT, capture_output=True, text=True, check=False)  # noqa: S603
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "ok"
