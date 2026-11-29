# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Each role's code calls exactly the AWS operations IAM_ACTIONS.md lists for it.

The read API calls no mutating operation and does not import the action code.
"""

from __future__ import annotations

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
READ_FILES = sorted(p for p in PACKAGE.rglob("*.py") if ACTIONS not in p.parents and p != AUTHORIZER_FILE)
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
OPT_IN_FILES = (POSTURE_FILE, DATA_ACCESS_FILE, ORGANIZATIONS_FILE)
OPT_IN_OPERATIONS = (POSTURE_OPERATIONS, DATA_ACCESS_OPERATIONS, ORGANIZATIONS_OPERATIONS)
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

MUTATING = re.compile(
    r"^(create|update|delete|put|tag|untag|start|stop|submit|invoke|attach|detach|register|deregister|"
    r"associate|disassociate|set|modify|remove|add|enable|disable|cancel|approve|reject|batch|transact)_"
)
# start_query starts a read-only Logs Insights query.
READ_ONLY_EXCEPTIONS = {"start_query"}
CALL = re.compile(r"\bclient\.([a-z0-9_]+)\(")
PAGINATED = re.compile(r"""(?:paginate\(\s*[a-z_.()"\s]*?,|get_paginator\()\s*"([a-z0-9_]+)\"""")
OTHER_CALL = re.compile(r"\.(assume_role)\(")


def operations(files: list[Path]) -> set[str]:
    found: set[str] = set()
    for path in files:
        text = path.read_text()
        found.update(m for m in CALL.findall(text) if m != "get_paginator")
        found.update(PAGINATED.findall(text))
        found.update(OTHER_CALL.findall(text))
    return found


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
    """The posture reads, the data-access reads and the Organizations reads: one module and one section each."""
    for path, mapping, section in (
        (POSTURE_FILE, POSTURE_OPERATIONS, "Posture reads"),
        (DATA_ACCESS_FILE, DATA_ACCESS_OPERATIONS, "Data-access reads"),
        (ORGANIZATIONS_FILE, ORGANIZATIONS_OPERATIONS, "Organizations reads"),
    ):
        assert operations([path]) == set(mapping), path.name
        assert documented(section) == actions_of(mapping), section
        for action in documented(section):
            assert action.split(":")[1].startswith(("List", "Get", "Describe")), action
    # The sizes of the two policies a cell attaches, and of the statement of the read role.
    assert [len(actions_of(mapping)) for mapping in OPT_IN_OPERATIONS] == [12, 10, 3]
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
    listed = {*REGISTRAR_FILES, *APPROVER_FILES, *CONTAINMENT_FILES, SWEEPER_FILE}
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
    ):
        assert not {a for a in documented(section) if a.startswith("secretsmanager:")}, section
    # It assumes no role and reads nothing of a cell, a registry or the audit table.
    source = AUTHORIZER_FILE.read_text()
    assert "assume_role" not in source and "portal_api.aws" not in source and "portal_api.actions" not in source


def test_read_role_document_has_no_mutating_action():
    sections = ("Read role", "Cell reader role", "Organizations reads", "Posture reads", "Data-access reads")
    for action in set().union(*(documented(section) for section in sections)):
        name = action.split(":")[1]
        assert name.startswith(("List", "Get", "Describe", "Query", "AssumeRole")) or action == "logs:StartQuery", (
            action
        )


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
        "print('ok')\n"
    )
    result = subprocess.run([sys.executable, "-c", script], cwd=ROOT, capture_output=True, text=True, check=False)  # noqa: S603
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "ok"
