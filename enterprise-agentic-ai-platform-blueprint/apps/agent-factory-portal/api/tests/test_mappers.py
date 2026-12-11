# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Mappers for both registry schemas, agents, gateways, guardrails, traces, metrics and release evidence."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import pytest

from portal_api.mappers import agents as agent_mapper
from portal_api.mappers import guardrails as guardrail_mapper
from portal_api.mappers import mcp as mcp_mapper
from portal_api.mappers import observability as observability_mapper
from portal_api.mappers import registry as registry_mapper
from portal_api.mappers import release as release_mapper
from tests.conftest import (
    CELL_ACCOUNT,
    ENGINE_ARN,
    GATEWAY_ARN,
    ORPHAN_RUNTIME_ARN,
    REGION,
    RUNTIME_ARN,
    T0,
    agent_document,
    agent_record,
    gateway_bundle,
    runtime_bundle,
    tool_record,
)

SCHEMA_PATH = Path(__file__).resolve().parent.parent / "schemas" / "agent-governance-1.0.json"


# --- registry: tool-governance/1.0 ------------------------------------------


def test_tool_record_maps_to_catalogue_tool():
    tool = registry_mapper.catalog_tool(tool_record("tool-echo"))
    assert tool.model_dump() == {
        "tool_id": "tool-echo",
        "name": "tool-echo",
        "description": "tool-echo description",
        "owner": "platform-ai",
        "cost_centre": "platform",
        "status": "APPROVED",
        "version": "2.0.0",
        "target_arn": f"arn:aws:lambda:{REGION}:111111111111:function:tool-echo:PROD",
    }


def test_records_are_split_by_schema():
    records = [tool_record("tool-echo"), agent_record(), {"recordId": "x", "descriptors": {"custom": {"data": "{"}}}]
    assert [r["name"] for r in registry_mapper.tool_records(records)] == ["tool-echo"]
    assert [r["recordId"] for r in registry_mapper.agent_records(records)] == ["recAgent0001"]
    assert set(registry_mapper.tool_index(records)) == {"tool-echo"}


@pytest.mark.parametrize(
    "descriptors",
    [
        {"custom": {"data": json.dumps({"schemaVersion": "s/1"})}},
        {"custom": {"inlineContent": json.dumps({"schemaVersion": "s/1"})}},
        {"custom": {"schemaVersion": "s/1"}},
        {"custom": json.dumps({"schemaVersion": "s/1"})},
    ],
)
def test_governance_document_accepts_known_descriptor_forms(descriptors):
    assert registry_mapper.schema_of({"descriptors": descriptors}) == "s/1"


@pytest.mark.parametrize(
    "descriptors", [None, {}, {"custom": {"data": "[1]"}}, {"custom": {"data": "nope"}}, {"mcp": {}}]
)
def test_governance_document_tolerates_other_records(descriptors):
    assert registry_mapper.governance_document({"descriptors": descriptors}) is None


# --- registry: agent-governance/1.0 -----------------------------------------


def test_agent_schema_file_matches_fixture():
    schema = json.loads(SCHEMA_PATH.read_text())
    assert schema["properties"]["schemaVersion"]["const"] == registry_mapper.AGENT_SCHEMA
    assert schema["additionalProperties"] is False
    document = agent_document()
    assert set(document) == set(schema["properties"])
    assert set(schema["required"]) <= set(document)
    assert set(schema["properties"]["goldenPath"]["properties"]) == {"name", "version"}
    assert set(schema["properties"]["evaluation"]["properties"]) == {"verdict", "runId", "completedAt"}


def test_agent_governance_document_is_mapped():
    governance = registry_mapper.agent_governance(agent_record())
    assert governance.tenant_id == "ws1"
    assert governance.agent_id == "travel-agent"
    assert governance.owner_group == "travel-owners"
    assert governance.golden_path == {"name": "strands-runtime", "version": "1.2.0"}
    assert governance.subscribed_tool_ids == ["tool-echo"]
    assert governance.policy_engine_mode == "LOG_ONLY"
    assert governance.evaluation == {"verdict": "passed", "runId": "run-1", "completedAt": "2026-01-15T12:00:00Z"}


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        ("DRAFT", "proposed"),
        ("PENDING_APPROVAL", "pending_approval"),
        ("APPROVED", "approved"),
        ("REJECTED", "rejected"),
        ("DEPRECATED", "deprecated"),
        ("CREATING", "proposed"),
        ("UPDATE_FAILED", "proposed"),
        ("SOMETHING_NEW", "proposed"),
    ],
)
def test_lifecycle_state_comes_from_native_record_status(status, expected):
    assert registry_mapper.lifecycle_state({"status": status}) == expected


# --- agents -------------------------------------------------------------------


def test_registered_agent_merges_record_and_runtime(settings):
    cell = settings.cells[0]
    runtime = agent_mapper.runtime_from_bundle(runtime_bundle(), cell)
    entry = agent_mapper.registered_agent(agent_record("PENDING_APPROVAL"), runtime, cell)
    agent = entry.agent
    assert agent.id == "recAgent0001"
    assert agent.name == "travel-agent"
    assert agent.record_name == "agent-ws1-travel-agent-nonprod"
    assert agent.lifecycle_state == "pending_approval"
    assert agent.registration == "registered"
    assert agent.purpose == "Plans trips for employees."
    assert agent.sponsor_email == "travel-owners@example.com"
    assert agent.data_classification == "Confidential"
    assert agent.agent_arn == RUNTIME_ARN
    assert agent.agent_arns == {"nonprod": RUNTIME_ARN}
    assert agent.mcp_server_ids == ["ws1-tools-abcdefghij"]
    assert agent.region == REGION and agent.account_id == CELL_ACCOUNT
    assert agent.runtime_status == "ready"
    assert agent.created_at == "2026-01-15T12:00:00Z"
    assert entry.owner_group == "travel-owners"
    assert entry.links == [agent_mapper.GatewayLink("ws1-tools-abcdefghij", GATEWAY_ARN, "registry", ("tool-echo",))]
    assert entry.access_cell is cell


def test_registered_agent_without_runtime_is_registered_origin():
    record = agent_record(runtimeArn=None, gatewayArn=None)
    entry = agent_mapper.registered_agent(record, None, None)
    assert entry.agent.origin == "Registered"
    assert entry.agent.agent_arn is None and entry.agent.agent_arns is None
    assert entry.links == []
    assert agent_mapper.runtime_status(entry, reachable=False).status == "not_deployed"


def test_discovered_agent_from_runtime_tags(settings):
    cell = settings.cells[0]
    runtime = agent_mapper.runtime_from_bundle(runtime_bundle(ORPHAN_RUNTIME_ARN), cell)
    entry = agent_mapper.discovered_agent(runtime, cell)
    agent = entry.agent
    assert agent.id == "orphan_agent-ZyXwVu9876"
    assert agent.lifecycle_state == "discovered"
    assert agent.registration == "discovered"
    assert agent.name == "travel-agent"
    assert agent.tenant_id == "ws1"
    assert agent.environment == "nonprod"
    assert agent.governance is None
    assert entry.owner_group is None


def test_runtime_status_vocabulary(settings):
    cell = settings.cells[0]
    for native, expected in [
        ("READY", "ready"),
        ("CREATING", "creating"),
        ("UPDATING", "updating"),
        ("UPDATE_FAILED", "failed"),
        ("MYSTERY", "unknown"),
    ]:
        runtime = agent_mapper.runtime_from_bundle(runtime_bundle(status=native), cell)
        status = agent_mapper.runtime_status(agent_mapper.discovered_agent(runtime, cell), reachable=True)
        assert status.status == expected
        assert status.image_tag == "v2"
        assert status.stage == "nonprod"
    missing = agent_mapper.registered_agent(agent_record(), None, cell)
    assert agent_mapper.runtime_status(missing, reachable=False).status == "unknown"


def test_deployments_from_runtime_versions_newest_first(settings):
    cell = settings.cells[0]
    entry = agent_mapper.discovered_agent(agent_mapper.runtime_from_bundle(runtime_bundle(), cell), cell)
    versions = [
        {
            "agentRuntimeId": "travel_agent-AbCdEf1234",
            "agentRuntimeVersion": "1",
            "status": "READY",
            "lastUpdatedAt": T0,
        },
        {
            "agentRuntimeId": "travel_agent-AbCdEf1234",
            "agentRuntimeVersion": "2",
            "status": "UPDATE_FAILED",
            "lastUpdatedAt": T0 + dt.timedelta(hours=1),
        },
    ]
    rows = agent_mapper.deployments(entry, versions, limit=10)
    assert [(r.image_tag, r.outcome) for r in rows] == [("v2", "failed"), ("v1", "succeeded")]
    assert rows[0].id == "travel_agent-AbCdEf1234:v2"
    assert len(agent_mapper.deployments(entry, versions, limit=1)) == 1


# --- gateways ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("configuration", "expected"),
    [
        (None, "none"),
        ({}, "none"),
        ({"mode": "ENFORCE"}, "none"),
        ({"arn": ENGINE_ARN, "mode": "LOG_ONLY"}, "log_only"),
        ({"arn": ENGINE_ARN, "mode": "ENFORCE"}, "enforce"),
        ({"arn": ENGINE_ARN, "mode": "SOMETHING"}, "none"),
    ],
)
def test_enforcement_mode(configuration, expected):
    gateway = {"policyEngineConfiguration": configuration} if configuration is not None else {}
    assert mcp_mapper.enforcement_mode(gateway) == expected


def test_gateway_tools_join_registry_tool_records(settings):
    index = registry_mapper.tool_index([tool_record("tool-echo")])
    entry = mcp_mapper.gateway_entry(gateway_bundle("ENFORCE"), settings.cells[0], index)
    server = entry.server
    assert server.id == "ws1-tools-abcdefghij"
    assert server.kind == "gateway"
    assert server.cedar_enforcement_mode == "enforce"
    assert server.cedar_policy_engine_id == "ws1_engine-klmnopqrst"
    assert server.authorizer_type == "AWS_IAM"
    assert server.tenant_id == "ws1"
    assert entry.has_policy is True
    echo, connector = server.available_tools
    assert (echo.name, echo.registered, echo.owner, echo.cost_centre, echo.status, echo.version) == (
        "tool-echo",
        True,
        "platform-ai",
        "platform",
        "APPROVED",
        "2.0.0",
    )
    assert echo.description == "Echoes the input."
    assert echo.input_schema == {"type": "object"}
    assert (connector.name, connector.registered, connector.target_type) == ("inference-connector", False, "CONNECTOR")
    assert connector.input_schema == {}


def test_gateway_without_policy_engine(settings):
    entry = mcp_mapper.gateway_entry(gateway_bundle(None), settings.cells[0], {})
    assert entry.enforcement_mode == "none"
    assert entry.has_policy is False
    assert entry.server.cedar_policy_engine_arn is None


def test_policy_set_returns_cedar_text_as_is_and_not_editable(settings):
    entry = mcp_mapper.gateway_entry(gateway_bundle("LOG_ONLY"), settings.cells[0], {})
    permit = 'permit(\n  principal,\n  action == AgentCore::Action::"tool-echo",\n  resource\n);'
    forbid = "// containment\nforbid(principal, action, resource);"
    policies = [
        {"policyId": "p1", "name": "allow_echo", "status": "ACTIVE", "definition": {"cedar": {"statement": permit}}},
        {"policyId": "p2", "name": "deny_all", "status": "ACTIVE", "definition": {"cedar": {"statement": forbid}}},
    ]
    result = mcp_mapper.policy_set(entry, policies)
    assert result.enforcement_mode == "log_only"
    assert result.engine_id == "ws1_engine-klmnopqrst"
    assert result.editable is False
    assert [(p.policy_id, p.effect, p.cedar_text, p.editable, p.managed) for p in result.policies] == [
        ("p1", "allow", permit, False, False),
        ("p2", "deny", forbid, False, False),
    ]


# POLICY-1: a policy stored in the service's own policy language, and one with no statement.

GUARDRAIL_FORBID = 'forbid (principal, action == AgentCore::Action::"tool-echo", resource) when guardrails { "pii" };'


def test_a_policy_stored_in_the_policy_form_is_shown_with_its_statement_and_its_own_effect(settings):
    """It was shown with an empty text and as a permit, also when it is a forbid."""
    entry = mcp_mapper.gateway_entry(gateway_bundle("ENFORCE"), settings.cells[0], {})
    stored = {
        "policyId": "p1",
        "name": "no_pii",
        "status": "ACTIVE",
        "definition": {"policy": {"statement": GUARDRAIL_FORBID}},
    }
    (row,) = mcp_mapper.policy_set(entry, [stored]).policies
    assert (row.effect, row.cedar_text, row.definition_form) == ("deny", GUARDRAIL_FORBID, "policy")
    assert (row.editable, row.managed, row.name) == (False, False, "no_pii")
    # Twin: the same statement stored as Cedar, and a permit in the policy form.
    as_cedar = {**stored, "definition": {"cedar": {"statement": GUARDRAIL_FORBID}}}
    (row,) = mcp_mapper.policy_set(entry, [as_cedar]).policies
    assert (row.effect, row.cedar_text, row.definition_form) == ("deny", GUARDRAIL_FORBID, "cedar")
    permit = "permit(principal, action, resource) when temporal { true };"
    (row,) = mcp_mapper.policy_set(entry, [{**stored, "definition": {"policy": {"statement": permit}}}]).policies
    assert (row.effect, row.cedar_text, row.definition_form) == ("allow", permit, "policy")
    # Where a definition holds both forms, the Cedar statement is the one that is shown.
    both = {**stored, "definition": {"cedar": {"statement": permit}, "policy": {"statement": GUARDRAIL_FORBID}}}
    (row,) = mcp_mapper.policy_set(entry, [both]).policies
    assert (row.cedar_text, row.definition_form) == (permit, "cedar")


@pytest.mark.parametrize(
    "definition",
    [
        None,
        {},
        {"cedar": {}},
        {"cedar": {"statement": ""}},
        {"cedar": {"statement": None}},
        {"policy": {"statement": ""}},
        {"policyGeneration": {"policyGenerationId": "gen-abcdefghij", "policyGenerationAssetId": "asset-1"}},
        {"cedar": "permit(principal, action, resource);"},  # not the form the service gives
        "permit(principal, action, resource);",
    ],
)
def test_a_policy_with_no_statement_has_an_unknown_effect_and_is_never_a_permit(settings, definition):
    entry = mcp_mapper.gateway_entry(gateway_bundle("ENFORCE"), settings.cells[0], {})
    stored = {"policyId": "p1", "name": "being_generated", "status": "CREATING", "definition": definition}
    (row,) = mcp_mapper.policy_set(entry, [stored]).policies
    assert (row.effect, row.cedar_text, row.definition_form) == ("unknown", "", None)
    # Twin: with its statement it is what the statement says.
    stored["definition"] = {"cedar": {"statement": "permit(principal, action, resource);"}}
    assert mcp_mapper.policy_set(entry, [stored]).policies[0].effect == "allow"


@pytest.mark.parametrize(
    ("statement", "effect"),
    [
        ("permit(principal, action, resource);", "allow"),
        ("forbid(principal, action, resource);", "deny"),
        ("// containment\nforbid(principal, action, resource);", "deny"),
        ('@id("no-delete")\nforbid(principal, action == Action::"delete", resource);', "deny"),
        ('@id("a")\n@reason("say \\"no\\"")\npermit(principal, action, resource);', "allow"),
        # A policy is judged by every statement it holds, and not by its first.
        ("permit(principal, action, resource);\n\nforbid(principal, action, resource);", "deny"),
        ("forbid(principal, action, resource);\n\npermit(principal, action, resource);", "deny"),
        (
            'permit(principal, action == Action::"a", resource);\npermit(principal, action == Action::"b", resource);',
            "allow",
        ),
        # What stands in a string or in a comment is neither a statement nor its end.
        ('permit(principal, action, resource) when { context.note == "forbid; everything" };', "allow"),
        ("// forbid(principal, action, resource);\npermit(principal, action, resource); // forbid?", "allow"),
        ('permit(principal, action, resource) when { context.url == "https://example.com/a;b" };', "allow"),
        # A statement ends at a ``;`` that is outside every bracket, and not at one inside a condition.
        ("permit (principal, action, resource) when temporal { a; b };", "allow"),
        ("permit (principal, action, resource) when temporal { a; b };\nforbid (principal, action, resource);", "deny"),
        (
            "permit (principal, action, resource) when { [1, 2].contains(1) };\npermit (principal, action, resource);",
            "allow",
        ),
        # The conditions the service's policy language adds to Cedar's, as its developer guide writes them.
        (
            'permit (principal, action == AgentCore::Action::"t___approve", resource)\n'
            'when temporal {\n    formerly within 5m AgentCore::Action::"t___status"::request{\n'
            "        eventResource: resource\n    }\n};",
            "allow",
        ),
        (
            'forbid (principal, action == AgentCore::Action::"t___refund", resource) when guardrails { '
            'BedrockGuardrails::ContentFilter(["VIOLENCE"], [context.input.reason])["VIOLENCE"]'
            '.confidenceScore.greaterThan(decimal("0.4")) };',
            "deny",
        ),
        # Text that is not permit and forbid statements is not known, and never a permit.
        ("permitted(principal, action, resource);", "unknown"),
        ("forbidden(principal, action, resource);", "unknown"),
        # Cedar writes the two words in lower case. A forbid in another case is shown as one, as it
        # always was. A permit in another case is not taken for a permit.
        ("FORBID(principal, action, resource);", "deny"),
        ("Permit(principal, action, resource);", "unknown"),
        ("permit(principal, action, resource);\nPermit(principal, action, resource);", "unknown"),
        ("Permit(principal, action, resource);\nForbid(principal, action, resource);", "deny"),
        ("garbage; permit(principal, action, resource);", "unknown"),
        ("when { true };", "unknown"),
        ('"forbid(principal, action, resource);"', "unknown"),
        ("   \n  ", "unknown"),
        ("// only a comment", "unknown"),
    ],
)
def test_the_effect_of_a_policy_is_read_from_every_statement_it_holds(settings, statement, effect):
    entry = mcp_mapper.gateway_entry(gateway_bundle("ENFORCE"), settings.cells[0], {})
    stored = {"policyId": "p1", "name": "p", "status": "ACTIVE", "definition": {"cedar": {"statement": statement}}}
    (row,) = mcp_mapper.policy_set(entry, [stored]).policies
    assert (row.effect, row.cedar_text) == (effect, statement)  # the text is returned as stored, whatever it is
    assert {mcp_mapper.EFFECT_ALLOW, mcp_mapper.EFFECT_DENY, mcp_mapper.EFFECT_UNKNOWN} == {"allow", "deny", "unknown"}


def test_the_documents_say_how_a_policys_statement_and_effect_are_read():
    root = Path(__file__).resolve().parent.parent
    readme = " ".join((root / "README.md").read_text(encoding="utf-8").split())
    contract = " ".join((root / "ACTIONS_CONTRACT.md").read_text(encoding="utf-8").split())
    iam = " ".join((root / "IAM_ACTIONS.md").read_text(encoding="utf-8").split())
    for phrase in (
        "(`definition_form`: `cedar`, or `policy` for a statement in the service's own policy language; null, with "
        "an empty text, when the definition holds no statement)",
        "`deny` when one of them is a forbid, `allow` when every one of them is a permit, `unknown` when no "
        "statement was read or the text is not permit and forbid statements",
        "A policy is never shown as a permit because its statement was not found.",
        "a policy that is not stored as Cedar",
        "it is never analysed here, also when its text reads like one of the three permits",
        "That a policy's definition is one of three (`cedar`, `policy`, `policyGeneration`)",
        "A statement is hashed in whichever form the policy's definition holds it (`cedar` or `policy`)",
    ):
        assert phrase in readme, phrase
    for phrase in (
        'effect: "allow" | "deny" | "unknown"; sha256: string',
        "in whichever form its definition holds it (`cedar`, or `policy` for a statement in the service's own "
        "policy language)",
        "A client shows `unknown` as neither a permit nor a forbid.",
    ):
        assert phrase in contract, phrase
    assert "(only for a policy whose list entry holds no statement, neither under `cedar` nor under `policy`)" in iam
    # The words of the documents are the words of the code.
    assert (mcp_mapper.EFFECT_ALLOW, mcp_mapper.EFFECT_DENY, mcp_mapper.EFFECT_UNKNOWN) == ("allow", "deny", "unknown")


# --- guardrails ----------------------------------------------------------------


def test_guardrail_detail_maps_to_template_shape():
    detail = {
        "guardrailId": "abc123",
        "guardrailArn": f"arn:aws:bedrock:{REGION}:111111111111:guardrail/abc123",
        "name": "baseline",
        "description": "Baseline guardrail",
        "version": "DRAFT",
        "status": "READY",
        "contentPolicy": {"filters": [{"type": "HATE", "inputStrength": "HIGH", "outputStrength": "MEDIUM"}]},
        "topicPolicy": {"topics": [{"name": "Advice", "definition": "No advice", "examples": ["x"], "type": "DENY"}]},
        "sensitiveInformationPolicy": {
            "piiEntities": [{"type": "EMAIL", "action": "ANONYMIZE"}],
            "regexes": [{"name": "id", "pattern": "\\d+", "action": "BLOCK"}],
        },
        "wordPolicy": {"words": [{"text": "secret"}], "managedWordLists": [{"type": "PROFANITY"}]},
        "contextualGroundingPolicy": {
            "filters": [{"type": "GROUNDING", "threshold": 0.8}, {"type": "RELEVANCE", "threshold": 0.6}]
        },
        "createdAt": T0,
        "updatedAt": T0,
    }
    template = guardrail_mapper.from_detail(detail)
    assert template.template_id == "abc123" and template.status == "active" and template.read_only is True
    assert template.content_filters == [{"type": "HATE", "input_strength": "HIGH", "output_strength": "MEDIUM"}]
    assert template.denied_topics == [{"name": "Advice", "definition": "No advice", "examples": ["x"]}]
    assert template.pii_entities == [{"type": "EMAIL", "action": "ANONYMIZE"}]
    assert template.sensitive_regexes[0]["pattern"] == "\\d+"
    assert template.word_filter == {"enable_profanity": True, "blocked_words": ["secret"]}
    assert template.contextual_grounding == {"enabled": True, "grounding_threshold": 0.8, "relevance_threshold": 0.6}


def test_guardrail_summary_status_mapping():
    summary = {"id": "abc123", "arn": "arn", "name": "g", "status": "VERSIONING", "version": "DRAFT", "createdAt": T0}
    assert guardrail_mapper.from_summary(summary).status == "updating"
    assert guardrail_mapper.from_summary({**summary, "status": "FAILED"}).status == "failed"


# --- traces and metrics ----------------------------------------------------------


def test_trace_row_from_query_result():
    row = observability_mapper.trace_row(
        {
            "traceId": "0123456789abcdef0123456789abcdef",
            "start_ns": "1768478400" + "000000500",
            "duration_ns": "3634818918",
            "input_tokens": "1200",
            "output_tokens": "300",
            "total_tokens": "1500",
            "http_status": "200",
            "user_id": "reviewer",
            "session_id": "session-1",
            "error_spans": "0",
        }
    )
    assert row is not None
    assert row.id == "0123456789abcdef0123456789abcdef"
    assert row.timestamp == "2026-01-15T12:00:00Z"
    assert row.latency_ms == 3634.8
    assert (row.input_tokens, row.output_tokens, row.total_tokens) == (1200, 300, 1500)
    assert row.status == "ok" and row.cost_usd == 0.0


def test_trace_row_status_and_missing_values():
    assert observability_mapper.trace_row({}) is None
    assert observability_mapper.trace_row({"traceId": "t", "error_spans": "2"}).status == "error"
    assert observability_mapper.trace_row({"traceId": "t", "http_status": "502"}).status == "error"
    assert observability_mapper.trace_row({"traceId": "t", "http_status": "404"}).status == "client_error"
    bare = observability_mapper.trace_row({"traceId": "t"})
    assert bare.timestamp is None and bare.latency_ms is None and bare.total_tokens is None


def test_agent_metrics_combines_cloudwatch_and_span_tokens():
    start = dt.datetime(2026, 1, 14, tzinfo=dt.UTC)
    end = dt.datetime(2026, 1, 15, 12, tzinfo=dt.UTC)
    series = {
        "m_invocations": {"2026-01-14": 4.0, "2026-01-15": 6.0},
        "m_system_errors": {"2026-01-15": 1.0},
        "m_user_errors": {"2026-01-15": 2.0},
        "m_latency": {"2026-01-14": 1000.0, "2026-01-15": 2000.0},
    }
    metrics = observability_mapper.agent_metrics(
        series,
        "m",
        start,
        end,
        token_days=[{"day": "2026-01-15 00:00:00.000", "tokens": "500"}],
        token_models=[{"model": "model-a", "input_tokens": "300", "output_tokens": "50"}],
        user_rows=[{"user_id": "u1", "traces": "3"}],
        warnings=["w"],
    )
    assert metrics.totals.model_dump() == {"traces": 10, "cost_usd": 0.0, "tokens": 500}
    assert [(d.date, d.traces, d.tokens, d.errors) for d in metrics.daily] == [
        ("2026-01-14", 4, 0, 0),
        ("2026-01-15", 6, 500, 3),
    ]
    assert metrics.by_model[0].model_dump() == {"model": "model-a", "cost_usd": 0.0, "tokens": 350}
    assert metrics.by_user[0].traces == 3
    assert metrics.runtime.latency_avg_ms == 1600.0
    assert metrics.runtime.system_errors == 1 and metrics.runtime.user_errors == 2
    assert metrics.cost_available is False and metrics.warnings == ["w"]


# --- release evidence -------------------------------------------------------------


@pytest.mark.parametrize(
    ("pipeline_status", "gate_status", "expected"),
    [
        ("Succeeded", "Succeeded", "passed"),
        ("Failed", "Failed", "failed"),
        ("InProgress", "InProgress", "running"),
        ("InProgress", None, "running"),
        ("Failed", None, "error"),
        ("Superseded", None, "error"),
        ("Failed", "Abandoned", "error"),
    ],
)
def test_run_status(pipeline_status, gate_status, expected):
    assert release_mapper.run_status(pipeline_status, gate_status) == expected


def test_eval_runs_from_pipeline_executions():
    items = [
        {
            "execution": {
                "pipelineExecutionId": "exec-1",
                "status": "Failed",
                "startTime": T0,
                "lastUpdateTime": T0 + dt.timedelta(minutes=7),
                "sourceRevisions": [{"actionName": "Source", "revisionId": "rev-1", "revisionSummary": "first"}],
                "trigger": {"triggerType": "Webhook", "triggerDetail": "arn:aws:sts::111111111111:assumed-role/x/y"},
            },
            "gate": None,
        },
        {
            "execution": {
                "pipelineExecutionId": "exec-2",
                "status": "Succeeded",
                "startTime": T0 + dt.timedelta(hours=1),
                "lastUpdateTime": T0 + dt.timedelta(hours=2),
                "sourceRevisions": [{"revisionId": "rev-2"}],
            },
            "gate": {
                "actionName": "EvaluationGate",
                "status": "Succeeded",
                "startTime": T0 + dt.timedelta(minutes=70),
                "lastUpdateTime": T0 + dt.timedelta(minutes=80),
                "output": {"executionResult": {"externalExecutionSummary": "All thresholds met"}},
            },
        },
    ]
    runs = release_mapper.eval_runs("agent-1", "nonprod", "agenticai-workload-ws1-travel-agent", items)
    assert [r.run_id for r in runs.runs] == ["exec-2", "exec-1"]
    newest, oldest = runs.runs
    assert newest.status == "passed" and newest.gate.passed is True and newest.git_sha == "rev-2"
    assert "All thresholds met" in newest.gate.reasons
    assert newest.pipeline.evaluation_gate_status == "Succeeded"
    assert oldest.status == "error" and oldest.gate.passed is False
    assert oldest.pipeline.trigger_type == "Webhook"
    assert "111111111111" not in oldest.model_dump_json()
    assert runs.current_run.run_id == "exec-2" and runs.current_build_tag == "rev-2"
