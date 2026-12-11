# SPDX-License-Identifier: Apache-2.0
# Derived from Agentic Governance Platform (Apache-2.0); modified for the Agent Factory Portal.
"""Response models that keep the console's existing wire shapes.

Field names and meanings follow the console front end's client types. Fields
marked "portal addition" are additive: they carry blueprint facts the original
shapes have no place for and can be ignored by a client that does not know them.
Everything here is a read model; the Agent Factory Portal has no write path.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from portal_api.models.portal import AuditEvent, ReadScopeInfo
from portal_api.models.release import PendingApproval, ReleaseApproval, ReleaseEvidence

# --- Current user ------------------------------------------------------------


class UserInfo(BaseModel):
    email: str
    role: str  # "admin" | "operator" | "viewer"
    role_level: int
    can_deploy: bool = False
    oid: str | None = None
    name: str | None = None
    tenants: list[dict[str, Any]] = Field(default_factory=list)
    # portal additions
    portal_role: str
    # The person's own groups: the user pool groups an administrator put the person into and,
    # for a federated person, the groups the identity provider sent. Not the group a user pool
    # keeps for an identity provider (``<user pool id>_<provider name>``), which every federated
    # person is in: it is no group of the person (``portal_api/identity/provider.py``).
    groups: list[str] = Field(default_factory=list)
    identity_provider: str
    read_only: bool = True
    # Which registration actions to offer. The action functions enforce this themselves.
    can_register: bool = False
    can_approve: bool = False
    can_contain: bool = False
    can_release: bool = False  # still subject to the two-person rule, see contained_by_me
    # Whether the caller is shown the billed cost of the fleet (``/cost/summary``): one of the
    # caller's groups gives the finops or the platform role. A read, and no authority.
    can_read_fleet_cost: bool = False
    # Whether the caller's role may answer the production approval of a Workload pipeline, and
    # release approval is switched on in this deployment. The release approval function enforces
    # it, with the tenant of the pipeline and the rules of a decision (``portal_api/release.py``).
    can_approve_release: bool = False
    # Whether change proposals are switched on in this deployment and the caller's role may
    # propose a change of some kind, or decide one. Which kind follows the role
    # (``portal_api/authorities.py``), and every request also needs the tenant of the Workstream.
    # The two proposal functions enforce all of it (``portal_api/proposals.py``).
    can_propose: bool = False
    can_decide_proposals: bool = False
    authorities: list[str] = Field(default_factory=list)  # "registrar", "approver"
    # Tenants the caller acts for: ["*"] for every tenant, null when the read API is not told.
    registration_tenants: list[str] | None = None
    # What the caller reads: the whole fleet, or only the tenants listed. ``tenants`` above (the
    # name list) holds the same tenants for a caller who reads by tenant.
    read_scope: ReadScopeInfo = Field(default_factory=ReadScopeInfo)
    # The caller's own caller key: what to send in ``X-Portal-Caller`` on every other request. It
    # is the one the gateway authorizer made for this request. Null where no such authorizer
    # stands in front of the function (a local run): no header is then sent, and none is asked for.
    caller_key: str | None = None


# --- Agents ------------------------------------------------------------------


class AgentGovernance(BaseModel):
    """Portal addition: the blueprint governance document behind a registered agent."""

    tenant_id: str | None = None
    agent_id: str | None = None
    application_id: str | None = None
    environment: str | None = None
    owner_group: str | None = None
    contact: str | None = None
    sponsor: str | None = None  # the accountable person
    review_by: str | None = None  # YYYY-MM-DD
    business_purpose: str | None = None
    risk_class: str | None = None
    data_classification: str | None = None
    cost_centre: str | None = None
    framework: str | None = None
    golden_path: dict[str, str] | None = None
    runtime_arn: str | None = None
    gateway_arn: str | None = None
    memory_id: str | None = None
    subscribed_tool_ids: list[str] = Field(default_factory=list)
    policy_engine_arn: str | None = None
    policy_engine_mode: str | None = None
    source_revision: str | None = None
    evaluation: dict[str, Any] | None = None
    record_version: str | None = None


class AgentFlags(BaseModel):
    """Portal addition. Each flag is true, false, or null.

    Null means that the flag cannot be known, except on an agent whose
    ``obligations_closed`` is true: there ``unmanaged``, ``ownerless``,
    ``review_overdue`` and ``inactive`` are null because they do not apply.
    """

    unmanaged: bool | None = None  # no APPROVED registration
    ownerless: bool | None = None  # registered, but no accountable owner
    review_overdue: bool | None = None  # the effective review date has passed
    inactive: bool | None = None  # no invocation in the inactivity window
    contained: bool | None = None  # the Runtime's resource policy holds the containment statement


class RiskReason(BaseModel):
    code: str
    severity: str  # low | medium | high | critical
    detail: str


class AgentRisk(BaseModel):
    """Portal addition. ``level`` is the highest severity among ``reasons``; ``low`` when there are none."""

    level: str = "low"
    reasons: list[RiskReason] = Field(default_factory=list)


class Agent(BaseModel):
    id: str
    name: str
    purpose: str | None = None
    sponsor_oid: str | None = None
    sponsor_email: str | None = None
    business_unit: str | None = None
    region: str | None = None
    data_classification: str | None = None
    platform: str | None = "aws_bedrock"
    framework: str | None = None
    mcp_server_ids: list[str] = Field(default_factory=list)
    declared_mcp_server_ids: list[str] = Field(default_factory=list)
    origin: str = "Deployed"  # "Deployed" | "Registered"
    identity_status: str = "none"
    # "proposed" | "pending_approval" | "approved" | "rejected" | "deprecated", plus the
    # portal value "discovered" for a runtime that no registry record references yet.
    lifecycle_state: str
    endpoint_url: str | None = None
    auth_type: str = "none"
    agent_arn: str | None = None
    agent_arns: dict[str, str] | None = None
    trace_delivery: str | None = "auto"
    tenant_id: str | None = None
    published: bool = False
    created_at: str
    updated_at: str
    created_by: str | None = None
    # portal additions
    registration: Literal["registered", "discovered"] = "registered"
    # registered_and_detected | registered_only | detected_only
    inventory_state: str = "registered_only"
    detection_sources: list[str] = Field(default_factory=list)  # organization_registry, cell_reader
    inbound_authorizer: str | None = None  # "AWS_IAM" | "CUSTOM_JWT"; null when not known
    flags: AgentFlags = Field(default_factory=AgentFlags)
    risk: AgentRisk = Field(default_factory=AgentRisk)
    # True for a retired registration with no Runtime known: nothing is left that anyone could
    # act on. No risk rule applies to it (level low, no reasons), and the flags unmanaged,
    # ownerless, review_overdue and inactive are null because they do not apply, not because
    # they could not be read. The fleet summary counts none of its flags. It stays false while
    # the reader of the Runtime's account could not be used (reader_status "unreachable").
    obligations_closed: bool = False
    last_invoked_on: str | None = None  # last day with an invocation inside the inactivity window
    sponsor: str | None = None  # the accountable person, from the registration
    # YYYY-MM-DD. The effective review date: the latest attestation's (a review, or an approval of a
    # document that names a date), else the registration's own.
    review_by: str | None = None
    last_reviewed_at: str | None = None  # when the registration was last reviewed or approved with a date
    last_reviewed_by: str | None = None  # the reviewer's or approver's label
    omni_url: str | None = None  # the cell account's CloudWatch Omni domain, to link out to
    account_alias: str | None = None  # the configured alias of the agent's account; null when none is configured
    # "ok", "unreachable" (a reader is configured but could not be used) or "none" (no reader in the
    # agent's account: status, traces, metrics and containment state cannot be read).
    reader_status: str = "none"
    record_name: str | None = None  # the registry record's name, for a registered agent
    registry_status: str | None = None
    environment: str | None = None
    account_id: str | None = None
    runtime_status: str | None = None
    governance: AgentGovernance | None = None
    # The support class of the golden path the registration declares: "supported", "deprecated",
    # "unsupported", "not_in_catalog" or "not_declared" (``portal_api/golden_paths.py``). Declared,
    # not verified against the deployed image. Null when it does not apply (obligations_closed) or
    # the catalog of this deployment could not be read.
    golden_path_support: str | None = None
    # The state of each security service the risk level could draw on for this agent, as source ->
    # state (``portal_api/posture.py``): guardduty, security_hub, inspector, access_analyzer and
    # config, each enabled, not_enabled, not_granted, not_readable or not_applicable. A source that
    # is not enabled contributed nothing to the level. Null when there is nothing to read: the
    # agent has no Runtime that a cell reader read.
    posture_sources: dict[str, str] | None = None


class RuntimeStatus(BaseModel):
    agent_id: str
    stage: str
    status: str  # "ready" | "creating" | "updating" | "failed" | "not_deployed" | "unknown"
    runtime_arn: str | None = None
    image_tag: str | None = None
    checked_at: str
    detail: str | None = None


class Deployment(BaseModel):
    id: str
    repo_id: str = ""
    agent_id: str | None = None
    mcp_server_id: str | None = None
    stage: str
    seq_key: str
    image_tag: str
    source_sha: str | None = None
    build_id: str | None = None
    outcome: str  # "started" | "succeeded" | "failed"
    actor: str | None = None
    actor_kind: str | None = None
    started_at: str
    completed_at: str | None = None
    error: str | None = None


# --- Traces and metrics ------------------------------------------------------


class TraceRow(BaseModel):
    id: str
    timestamp: str | None = None
    name: str | None = None
    user_id: str | None = None
    latency_ms: float | None = None
    cost_usd: float = 0.0
    # portal additions
    status: str | None = None
    session_id: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None


class TracePage(BaseModel):
    data: list[TraceRow] = Field(default_factory=list)
    total: int = 0
    warnings: list[str] = Field(default_factory=list)  # portal addition


class MetricTotals(BaseModel):
    traces: int = 0
    cost_usd: float = 0.0
    tokens: int = 0


class DailyMetric(BaseModel):
    date: str
    traces: int = 0
    cost_usd: float = 0.0
    tokens: int = 0
    errors: int = 0  # portal addition


class ModelMetric(BaseModel):
    model: str
    cost_usd: float = 0.0
    tokens: int = 0


class UserMetric(BaseModel):
    user_id: str
    cost_usd: float = 0.0
    traces: int = 0


class RuntimeMetrics(BaseModel):
    """Portal addition: Amazon CloudWatch runtime metrics for the selected window."""

    invocations: int = 0
    system_errors: int = 0
    user_errors: int = 0
    throttles: int = 0
    latency_avg_ms: float | None = None


class AgentMetrics(BaseModel):
    totals: MetricTotals = Field(default_factory=MetricTotals)
    daily: list[DailyMetric] = Field(default_factory=list)
    by_model: list[ModelMetric] = Field(default_factory=list)
    by_user: list[UserMetric] = Field(default_factory=list)
    # portal additions
    runtime: RuntimeMetrics = Field(default_factory=RuntimeMetrics)
    cost_available: bool = False
    warnings: list[str] = Field(default_factory=list)


class AgentMetricRow(BaseModel):
    agent_id: str
    agent_name: str
    tenant_id: str | None = None
    totals: MetricTotals = Field(default_factory=MetricTotals)


class ScopeMetrics(AgentMetrics):
    by_agent: list[AgentMetricRow] = Field(default_factory=list)
    read_scope: ReadScopeInfo = Field(default_factory=ReadScopeInfo)


class ObservabilitySettings(BaseModel):
    langfuse_host: str | None = None
    configured: bool = True
    # portal additions
    backend: str = "cloudwatch"
    traces_log_group: str = "aws/spans"
    metrics_namespace: str = "AWS/Bedrock-AgentCore"


# --- Release evidence (the console's evaluation-run shape) ---------------------


class EvalGate(BaseModel):
    passed: bool
    reasons: list[str] = Field(default_factory=list)


class PipelineEvidence(BaseModel):
    """Portal addition: the pipeline execution a run row was derived from."""

    pipeline_name: str
    pipeline_region: str | None = None
    execution_id: str
    status: str
    source_revision: str | None = None
    source_summary: str | None = None
    trigger_type: str | None = None
    evaluation_gate_status: str | None = None
    evaluation_gate_summary: str | None = None
    evaluation_gate_started_at: str | None = None
    evaluation_gate_finished_at: str | None = None


class EvalRun(BaseModel):
    run_id: str
    repo_id: str = ""
    agent_id: str
    project_id: str = ""
    stage: str
    git_sha: str | None = None
    item_count: int | None = None
    digest: str | None = None
    build_tag: str | None = None
    trigger: str = "auto"
    started_by: str = "pipeline"
    started_at: str
    finished_at: str | None = None
    status: str  # running | passed | failed | error | not_observed | unknown
    config: dict[str, Any] = Field(
        default_factory=lambda: {
            "version": 1,
            "dataset": "",
            "checks": {"tools": "off", "args": "off", "no_error": False},
            "judges": [],
            "gate": {"checks": "all_pass", "judge_min_mean": 0},
        }
    )
    summary: dict[str, Any] | None = None
    gate: EvalGate | None = None
    regressions: list[str] = Field(default_factory=list)
    pipeline: PipelineEvidence | None = None  # portal addition


class EvalRuns(BaseModel):
    runs: list[EvalRun] = Field(default_factory=list)
    overrides: list[dict[str, Any]] = Field(default_factory=list)
    current_digest: str | None = None
    current_build_tag: str | None = None
    current_run: EvalRun | None = None
    warnings: list[str] = Field(default_factory=list)  # portal addition
    # portal additions: release approval. The production approval of the pipeline that waits for
    # an answer, the evidence beside it, and whether one waits at all and what the caller may do
    # about it. Both are null unless ``release_approval.state`` is "waiting". The token the
    # pipeline service issues for an approval is in none of them. ``release_approval`` also says
    # when the pipeline is paused at a manual approval that the portal does not decide.
    pending_approval: PendingApproval | None = None
    release_evidence: ReleaseEvidence | None = None
    release_approval: ReleaseApproval = Field(default_factory=ReleaseApproval)
    # The newest release decisions of the agent's Workstream that were taken through the portal,
    # newest first: at most 50 events, refusals of people who may decide included.
    release_decisions: list[AuditEvent] = Field(default_factory=list)
    release_decisions_truncated: bool = False  # the history holds older events that are not listed


# --- MCP servers (Workstream Tool Gateways) ----------------------------------


class McpTool(BaseModel):
    name: str
    description: str | None = None
    input_schema: dict[str, Any] = Field(default_factory=dict)
    # portal additions
    tool_id: str | None = None
    target_name: str | None = None
    target_type: str | None = None
    target_status: str | None = None
    registered: bool = False
    owner: str | None = None
    cost_centre: str | None = None
    status: str | None = None
    version: str | None = None


class McpServer(BaseModel):
    id: str
    name: str
    description: str | None = None
    kind: str = "gateway"
    owner_oid: str | None = None
    owner_email: str | None = None
    business_unit: str | None = None
    region: str | None = None
    data_classification: str | None = None
    endpoint_url: str | None = None
    version: str = "1"
    available_tools: list[McpTool] = Field(default_factory=list)
    gateway_arn: str | None = None
    cedar_policy_engine_id: str | None = None
    cedar_policy_engine_arn: str | None = None
    # "none" | "log_only" | "enforce", or "unknown" for a gateway that no reader read: "none" would
    # claim that it has no policy engine, which is not known.
    cedar_enforcement_mode: str = "none"
    gateway_id: str | None = None
    gateway_url: str | None = None
    runtime_arn: str | None = None
    identity_status: str = "none"
    lifecycle_state: str = "approved"
    tenant_id: str | None = None
    published: bool = False
    shared: bool = False
    created_at: str
    updated_at: str
    created_by: str | None = None
    # portal additions
    gateway_status: str | None = None
    authorizer_type: str | None = None
    environment: str | None = None
    account_id: str | None = None
    agent_id: str | None = None
    detection_sources: list[str] = Field(default_factory=list)  # organization_registry, cell_reader
    account_alias: str | None = None  # the configured alias of the gateway's account; null when none is configured
    # "ok": a cell reader read the gateway. Otherwise it is known from the organization registry
    # only: "none" (no reader in its account and Region), "unreachable" (the reader could not be
    # used) or "not_listed" (the reader works but did not list this gateway).
    reader_status: str = "ok"
    protocol: str | None = None  # for example MCP
    # For a gateway no reader read: why its targets and policy are not shown. For a reference: the
    # note that says what is shown and what is not.
    detail: str | None = None
    # True for a Tool Gateway of a tenant the caller does not hold, shown only because an agent
    # the caller reads links to it. It carries its name, policy mode and the tools those agents
    # subscribe to; no description, address, tenant, account, policy engine or target.
    reference: bool = False


class CedarPolicyRow(BaseModel):
    policy_id: str
    user_oid: str | None = None
    user_label: str | None = None
    tool: str | None = None
    # "allow": every statement of the policy is a permit. "deny": one of them is a forbid.
    # "unknown": no statement was read, or the text is not permit and forbid statements.
    effect: str
    conditions: list[dict[str, Any]] = Field(default_factory=list)
    managed: bool = False
    cedar_text: str  # the policy's statement as stored; empty when its definition holds none
    kind: str | None = None
    agent_app_id: str | None = None
    # portal additions
    name: str | None = None
    status: str | None = None
    editable: bool = False
    # The policy's own enforcement mode, as the service returns it: "ACTIVE", or "LOG_ONLY" for a
    # policy whose decision is logged and never enforced, whatever the gateway's mode. Null when
    # the service did not say; a policy is ACTIVE unless it was created otherwise.
    policy_mode: str | None = None
    # The member of the policy's definition that holds the statement, as the service names it:
    # "cedar", or "policy" (the service's own policy language, with clauses Cedar does not have).
    # Null when the definition holds no statement.
    definition_form: str | None = None


class CedarPolicySet(BaseModel):
    enforcement_mode: str = "none"
    engine_id: str | None = None
    policies: list[CedarPolicyRow] = Field(default_factory=list)
    editable: bool = False  # portal addition
    warnings: list[str] = Field(default_factory=list)  # portal addition


class PolicyEnforcement(BaseModel):
    enforcement_mode: str = "none"  # "none" | "log_only" | "enforce" | "unknown"
    engine_id: str | None = None  # portal addition
    detail: str | None = None  # portal addition: why the mode is unknown


# --- Grants (derived, read-only) ---------------------------------------------


class Grant(BaseModel):
    assignment_id: str
    principal_id: str
    principal_display: str
    principal_type: str = "ServicePrincipal"
    role: str = "Invoker"
    # portal additions
    source: str | None = None
    tool_ids: list[str] = Field(default_factory=list)
    derived: bool = True


class AgentMcpGrant(BaseModel):
    mcp_id: str
    mcp_name: str
    role: str = "Invoker"
    assignment_id: str
    # portal additions
    source: str | None = None
    tool_ids: list[str] = Field(default_factory=list)
    derived: bool = True


# --- Governance graph --------------------------------------------------------


class GraphNode(BaseModel):
    type: Literal["user", "group", "agent", "mcp"]
    id: str  # "<type>:<entity-id>"
    label: str
    ref_id: str
    metadata: dict[str, Any] = Field(default_factory=dict)


class GraphEdge(BaseModel):
    id: str
    source: str
    target: str
    type: Literal["access", "can_call"]
    role: str
    has_policy: bool = False


class GovernanceGraph(BaseModel):
    nodes: list[GraphNode] = Field(default_factory=list)
    edges: list[GraphEdge] = Field(default_factory=list)
    read_scope: ReadScopeInfo = Field(default_factory=ReadScopeInfo)


class PrincipalDetail(BaseModel):
    id: str
    display_name: str
    kind: Literal["user", "group"]
    user_principal_name: str | None = None
    mail: str | None = None
    job_title: str | None = None
    group_names: list[str] = Field(default_factory=list)


# --- Guardrails --------------------------------------------------------------


class GuardrailTemplate(BaseModel):
    template_id: str
    name: str
    description: str | None = None
    status: str  # "draft" | "creating" | "active" | "updating" | "failed" | "deleting" | "deleted"
    guardrail_id: str | None = None
    guardrail_arn: str | None = None
    guardrail_version: str | None = None
    content_filters: list[dict[str, Any]] = Field(default_factory=list)
    denied_topics: list[dict[str, Any]] = Field(default_factory=list)
    pii_entities: list[dict[str, Any]] = Field(default_factory=list)
    sensitive_regexes: list[dict[str, Any]] = Field(default_factory=list)
    word_filter: dict[str, Any] | None = None
    contextual_grounding: dict[str, Any] | None = None
    status_history: list[dict[str, Any]] = Field(default_factory=list)
    created_by: str | None = None
    created_at: str
    updated_at: str
    read_only: bool = True  # portal addition
