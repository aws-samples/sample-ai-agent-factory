# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Response models for the endpoints that are new in the Agent Factory Portal."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from portal_api.containment_timing import CONTAIN_DELAY_SECONDS, RELEASE_DELAY_SECONDS

HealthState = Literal["healthy", "needs_attention", "critical", "no_data"]


class ReadScopeInfo(BaseModel):
    """What the caller was allowed to read for this answer.

    ``fleet``: everything the portal knows, and ``tenants`` is empty. ``tenants``:
    only the agents, Tool Gateways, registrations and cells of the tenants
    listed (sorted), which can be none. An answer that carries this counts and
    lists only what the scope holds, and gives no count of what it leaves out.
    """

    mode: Literal["fleet", "tenants"] = "tenants"
    tenants: list[str] = Field(default_factory=list)


class CellHealth(BaseModel):
    tenant_id: str
    agent_id: str
    environment: str
    account_alias: str
    region: str
    state: HealthState
    alarms_in_alarm: int = 0
    reachable: bool = True
    omni_url: str | None = None  # the cell account's CloudWatch Omni domain, to link out to
    alarms_total: int = 0
    # Agent.id of the agent deployed in this cell, when one is known; use it to link to the agent.
    agent_ref: str | None = None
    detail: str | None = None


class FleetTotals(BaseModel):
    cells: int = 0
    healthy: int = 0
    needs_attention: int = 0
    critical: int = 0
    no_data: int = 0
    unreachable: int = 0
    alarms_in_alarm: int = 0


class FleetHealth(BaseModel):
    checked_at: str
    cells: list[CellHealth] = Field(default_factory=list)
    totals: FleetTotals = Field(default_factory=FleetTotals)
    # The cells listed and the totals are those of this scope.
    read_scope: ReadScopeInfo = Field(default_factory=ReadScopeInfo)


class AgentAttention(BaseModel):
    agent_id: str
    name: str
    risk_level: str
    flags: list[str] = Field(default_factory=list)  # the names of the flags that are true
    reasons: list[dict[str, str]] = Field(default_factory=list)  # code, severity, detail


class FleetSummary(BaseModel):
    """Counts across the inventory the caller reads (``read_scope``), for the fleet overview."""

    generated_at: str
    agents_total: int = 0
    by_inventory_state: dict[str, int] = Field(default_factory=dict)
    by_lifecycle: dict[str, int] = Field(default_factory=dict)
    by_risk_level: dict[str, int] = Field(default_factory=dict)
    # Per flag: how many agents have it set, and for how many it is not known.
    flags: dict[str, int] = Field(default_factory=dict)
    flags_unknown: dict[str, int] = Field(default_factory=dict)
    gateways_total: int = 0
    gateways_by_policy_mode: dict[str, int] = Field(default_factory=dict)
    # "ok", "disabled" (no discovery registry configured) or the error code when it could not be read.
    organization_registry: str = "disabled"
    # The review attestations in the audit trail: "ok", "disabled" (no audit table configured) or the
    # error code when they could not be read. Then every review date is the registration's own.
    review_attestations: str = "disabled"
    unreachable_cells: int = 0
    inactive_days: int = 30
    # CloudWatch Omni domains of the configured cells, to link out to. omni_url is set when there is exactly one.
    omni_url: str | None = None
    omni_domains: list[OmniDomain] = Field(default_factory=list)
    # The agents at risk level high or critical, most severe first, at most 20.
    needs_attention: list[AgentAttention] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    # Every count above is of this scope. A Tool Gateway shown only as a reference is not counted.
    read_scope: ReadScopeInfo = Field(default_factory=ReadScopeInfo)


class OmniDomain(BaseModel):
    account_alias: str
    region: str | None = None
    url: str | None = None


class ObservedService(BaseModel):
    """An agent CloudWatch Omni observes in telemetry."""

    name: str
    node_type: str  # SERVICE | RESOURCE
    category: str | None = None  # always GEN_AI_AGENT: only agents are listed
    resource_id: str | None = None  # the Runtime ARN and the endpoint it was called through
    runtime_arn: str | None = None  # the Runtime ARN alone, when the resource id holds one
    region: str | None = None
    last_observed_at: str | None = None  # null when the node reports no observation time
    signals: list[str] = Field(default_factory=list)  # LOGS, METRICS, TRACES, CONFIG
    registered: bool = False  # the resource is a registered agent's Runtime
    detected: bool = False  # the resource is a Runtime that a detection source found
    matched_agent_id: str | None = None  # the id of that agent in /agents, to link to
    # The matched agent's inventory state, or "observed_only": seen in telemetry, not registered, not detected.
    inventory_state: str = "observed_only"
    omni_region: str | None = None  # the Region of the Omni domain that observed it
    account_alias: str | None = None  # the account that domain belongs to


class ObservedServices(BaseModel):
    checked_at: str
    window_hours: int
    services: list[ObservedService] = Field(default_factory=list)
    omni_url: str | None = None
    # The Omni domains that were read: "Observed by CloudWatch Omni in <region> of <account_alias>".
    domains: list[OmniDomain] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    read_scope: ReadScopeInfo = Field(default_factory=ReadScopeInfo)


class CatalogModel(BaseModel):
    model_id: str
    provider: str
    regions: list[str] = Field(default_factory=list)
    status: str


class CatalogTool(BaseModel):
    tool_id: str
    name: str
    description: str | None = None
    owner: str | None = None
    cost_centre: str | None = None
    status: str
    version: str | None = None
    target_arn: str | None = None


# --- Registrations (agent governance records) and their audit trail -------------


class GoldenPathInput(BaseModel):
    model_config = {"extra": "forbid"}

    name: str
    version: str


class EvaluationInput(BaseModel):
    model_config = {"extra": "forbid"}

    verdict: str
    run_id: str | None = None
    completed_at: str | None = None


class RegistrationInput(BaseModel):
    """Request body of create and update: the governance document's fields in snake_case.

    Types only; lengths, patterns and enumerations are checked against the
    canonical JSON schema after the body is turned into a document.
    """

    model_config = {"extra": "forbid"}

    tenant_id: str
    agent_id: str
    environment: str
    owner_group: str
    business_purpose: str
    risk_class: str
    data_classification: str
    cost_centre: str
    application_id: str | None = None
    contact: str | None = None
    sponsor: str | None = None
    review_by: str | None = None
    framework: str | None = None
    golden_path: GoldenPathInput | None = None
    runtime_arn: str | None = None
    gateway_arn: str | None = None
    memory_id: str | None = None
    subscribed_tool_ids: list[str] | None = None
    policy_engine_arn: str | None = None
    policy_engine_mode: str | None = None
    source_revision: str | None = None
    evaluation: EvaluationInput | None = None
    record_version: str | None = None


class DecisionInput(BaseModel):
    """Request body of approve and reject."""

    model_config = {"extra": "forbid"}

    reason: str = Field(min_length=1, max_length=1000)
    # Optional guard: the decision is refused (409) if the record's document changed since it was read.
    document_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class RetireInput(BaseModel):
    """Request body of retire."""

    model_config = {"extra": "forbid"}

    reason: str = Field(min_length=1, max_length=1000)


class ReviewInput(BaseModel):
    """Request body of a review attestation."""

    model_config = {"extra": "forbid"}

    reason: str = Field(min_length=1, max_length=1000)
    # After today (UTC) and at most 366 days ahead; checked when the request is decided.
    next_review_by: str = Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")


class Registration(BaseModel):
    record_id: str
    name: str
    status: str  # native registry status
    # The same status in the agent lifecycle vocabulary: proposed | pending_approval | approved |
    # rejected | deprecated. A retired registration is DEPRECATED and "deprecated".
    lifecycle_state: str = "proposed"
    status_reason: str | None = None
    record_version: str | None = None
    tenant_id: str | None = None
    agent_id: str | None = None
    environment: str | None = None
    document: dict[str, object]  # the governance document, snake_case keys
    document_sha256: str
    created_at: str | None = None
    updated_at: str | None = None


class RegistrationDetail(Registration):
    """One registration with who created, submitted and decided it, read from the audit trail.

    The people fields are null when the audit trail has no such event (for
    example a record published by a pipeline) or is not configured.
    """

    created_by: str | None = None
    created_by_label: str | None = None
    # Set while the record is PENDING_APPROVAL, APPROVED or REJECTED.
    submitted_by: str | None = None
    submitted_by_label: str | None = None
    submitted_at: str | None = None
    submitted_by_me: bool = False
    # Set while the record is APPROVED or REJECTED.
    decision: str | None = None  # "approve" | "reject"
    decided_by_label: str | None = None
    decided_at: str | None = None
    decision_reason: str | None = None  # the approver's full reason
    # The document as it was when last approved through the portal (snake_case), for a diff. Null when never.
    previous_approved: dict[str, object] | None = None
    # The latest attestation made through the portal: a review, or an approval of a document that
    # names a review date. Null when there is none.
    last_reviewed_at: str | None = None
    last_reviewed_by: str | None = None  # the reviewer's or approver's label
    # When the registration must be reviewed next: the latest attestation's date, else document.review_by.
    effective_review_by: str | None = None


class AuditEvent(BaseModel):
    event_id: str
    request_id: str
    at: str
    phase: str  # "intent" | "result"
    # create | update | submit | delete | approve | reject | retire | review; contain | release | sweep;
    # release_approve | release_reject (a decision on a pipeline's production approval)
    action: str
    outcome: str  # allowed | denied | failed | unchanged; a sweep can also be skipped
    reason: str
    actor_subject: str
    actor_label: str
    actor_role: str
    tenant_id: str | None = None
    record_id: str | None = None
    record_name: str | None = None
    document_sha256: str | None = None
    status_before: str | None = None
    status_after: str | None = None
    # A review, and the result of an approval that recorded a review date: that date, YYYY-MM-DD.
    next_review_by: str | None = None
    # The result event of a review, or of an approval that recorded a review date: the time of the
    # attestation it wrote (the same value as last_reviewed_at).
    attested_at: str | None = None
    # Containment events only.
    agent_id: str | None = None
    runtime_arn: str | None = None
    sessions_found: int | None = None
    sessions_stopped: int | None = None
    sessions_failed: int | None = None
    # The result of a contain: how many background sweeps it scheduled, and which (for example
    # "2,3"). The sweeper runs a sweep only when its number is in that list.
    sweeps_scheduled: int | None = None
    sweeps_scheduled_numbers: str | None = None
    # The result of a contain that did its work: how many background sweeps it meant to schedule.
    # 0 without a sweep queue. Absent on an event written before results held it.
    sweeps_wanted: int | None = None
    # A background sweep (action "sweep"): which one it is (1, 2 or 3), how many sessions had
    # already ended, and how long the sweep took.
    sweep: int | None = None
    sessions_not_active: int | None = None
    duration_ms: int | None = None
    # For example why sessions could not be listed; on a retirement, what retirement means; on an
    # approval, that its review date could not be recorded.
    detail: str | None = None
    # A release decision (release_approve, release_reject), in the history of a Workstream. There
    # ``tenant_id`` and ``agent_id`` are the Workstream's own, from the cell's configuration (the
    # agent id is not a registration's record id), ``status_before`` is the pipeline's word for an
    # approval that waits, and ``status_after`` is what the pipeline was told (Approved or
    # Rejected), or "unknown" when it is not known whether the pipeline received the decision.
    pipeline_name: str | None = None
    execution_id: str | None = None  # the pipeline execution whose approval waited
    approval_action: str | None = None  # the approval that was answered, as <stage>/<action>
    # The hash of the release evidence the person was shown, as the request carried it.
    evidence_sha256: str | None = None
    evidence_attested: bool | None = None  # true when the person stated that the evidence was reviewed
    # The approval of a change proposal, in the history of a Workstream's proposals: the proposal,
    # and the subject of the person who made it.
    proposal_id: str | None = None
    proposed_by: str | None = None


class RegistrationHistory(BaseModel):
    record_id: str
    # The newest events of the record's history, newest first: at most 200.
    events: list[AuditEvent] = Field(default_factory=list)
    events_truncated: bool = False  # the history holds older events that are not listed


class ActionResult(BaseModel):
    action: str
    outcome: str = "allowed"  # "unchanged" when there was nothing to change (retiring a retired record)
    reason: str
    request_id: str
    registration: Registration | None = None  # null after a delete
    # False when the action was performed but its result event could not be written.
    audit_complete: bool = True


# --- Containment -------------------------------------------------------------------


class ContainmentInput(BaseModel):
    """Request body of contain and release."""

    model_config = {"extra": "forbid"}

    reason: str = Field(min_length=1, max_length=1000)
    # Needed only for an agent that has no registration when more than one cell account can be contained.
    # It must be the Runtime's ARN exactly as the portal writes it: another spelling of the partition,
    # the Region or the account is refused (422). ASCII digits only: ``\d`` would accept others.
    runtime_arn: str | None = Field(
        default=None,
        pattern=r"^arn:aws[a-z-]{0,10}:bedrock-agentcore:[a-z0-9-]{1,30}:[0-9]{12}:runtime/[A-Za-z0-9_-]{1,100}$",
    )


class SessionsStopped(BaseModel):
    # "ok"; "ok; <what was incomplete>"; or "sessions could not be listed (<why>)" when no source could be read.
    discovery: str
    # Where the sessions were found, before de-duplication: the Runtime's spans and its session log streams.
    sources: dict[str, int] = Field(default_factory=lambda: {"spans": 0, "log_streams": 0})
    found: int = 0
    stopped: int = 0
    not_active: int = 0  # unknown or already ended: no stop was needed
    failed: int = 0
    not_attempted: int = 0  # the time budget ran out first
    stop_errors: list[str] = Field(default_factory=list)  # error codes of the stops that failed


class ContainmentStep(BaseModel):
    id: str  # policy | verify | sessions
    label: str
    status: str  # done | unchanged | partial | failed | skipped
    detail: str | None = None


class ContainmentResult(BaseModel):
    action: str  # contain | release
    outcome: str  # allowed | unchanged
    reason: str
    request_id: str
    agent_id: str
    runtime_arn: str
    state: str  # contained | not_contained, verified by reading the policy back
    changed: bool
    # Contain only: a statement with the portal's identifier that the portal had not written was
    # in the policy (it did not deny invocation) and was replaced by the portal's own.
    replaced_foreign_statement: bool = False
    policy_deleted: bool = False  # release only: the policy held nothing else, so it was deleted
    other_statements_kept: int = 0
    sessions: SessionsStopped | None = None  # contain only
    # What was done, step by step. partial is true when a step did not complete.
    steps: list[ContainmentStep] = Field(default_factory=list)
    partial: bool = False
    denied_actions: list[str] = Field(default_factory=list)  # contain: the invoke actions the statement denies
    # How long this change can take to apply everywhere: about a minute for contain, several
    # minutes for release (the service applies a policy change host by host).
    enforcement_delay_seconds: int = CONTAIN_DELAY_SECONDS
    # Contain only: the background sweeps that were scheduled, as seconds from now. Empty when
    # background sweeps are not configured, or could not be scheduled (a step then says why).
    sweeps_scheduled_in_seconds: list[int] = Field(default_factory=list)
    # Contain only: how many background sweeps this contain meant to schedule. 0 when background
    # sweeps are not configured, and on a contain that was answered at once. More than the length
    # of sweeps_scheduled_in_seconds when some could not be scheduled.
    sweeps_wanted: int = 0
    # Contain only, with outcome "unchanged": set when the agent was contained a moment ago and
    # this request therefore did nothing (no session was stopped, nothing was scheduled). It says
    # in how many seconds to ask again: when a contain does its work again, or, while a background
    # sweep has yet to report, the earliest that can be.
    retry_after_seconds: int | None = None
    audit_complete: bool = True


class ContainmentSweeps(BaseModel):
    """The background sweeps of the containment that holds."""

    scheduled: int = 0
    done: int = 0  # how many of them have run, whatever their outcome


class ContainmentView(BaseModel):
    agent_id: str
    state: str  # contained | not_contained | unknown
    runtime_arn: str | None = None
    enabled: bool = False  # the agent's cell has a containment role, so the actions can work
    contained_by: str | None = None
    contained_by_label: str | None = None
    contained_at: str | None = None
    reason: str | None = None
    contained_by_me: bool = False  # the caller contained it and therefore cannot release it
    # Why the state is unknown (for example no reader in the agent's account). Also set when the
    # state is not_contained although a statement with the portal's identifier is in the policy:
    # it is not the statement the portal writes (it may or may not deny invocation), and a
    # contain replaces it.
    detail: str | None = None
    partial: bool = False  # the containment that holds did not stop every session it found
    # How long a contain, and a release, can take to apply everywhere.
    enforcement_delay_seconds: int = CONTAIN_DELAY_SECONDS
    release_delay_seconds: int = RELEASE_DELAY_SECONDS
    # Background sweeps after the contain, and since when the agent is known to be quiet: the end
    # of the first sweep that started after every host applies the deny, listed every session and
    # left none running. Null until such a sweep has run.
    sweeps: ContainmentSweeps = Field(default_factory=ContainmentSweeps)
    quiet_at: str | None = None
    # Whether containing again is worth it, for every role. All three are null when the agent is
    # not contained, when enabled is false, and when nobody is on record as holding the containment.
    # In how many seconds a contain would do its work again; null means now. The rule the
    # containment function applies (sweeps.repeat_too_soon), on the events this view reads. It
    # can be set while repeat_reason is null (right after a clean contain).
    repeat_after_seconds: int | None = None
    # Why containing again is worth it: one word of sweeps.REPEAT_REASONS, or null.
    repeat_reason: str | None = None
    # The reason as a sentence, with no person, no cause and no duration.
    repeat_detail: str | None = None
    # The newest events of the Runtime's containment history, newest first: at most 200.
    events: list[AuditEvent] = Field(default_factory=list)
    events_truncated: bool = False  # the history holds older events that are not listed
    # True when the Runtime runs in an account and Region that cells of several tenants share. The
    # Runtime's own tenant-id tag then says which tenant it belongs to, and with that who may
    # contain and release it. An account is shared, for a caller, when cells of more than one
    # tenant the caller reads run there: a caller who holds one of its tenants is not told that
    # other tenants are there, and gets false.
    shared_account: bool = False
    # In a shared account: whether the tenant-tag guard was found on the account ("verified",
    # "not_found" or "unknown", as /fleet/shared-accounts reports it). Null when the account is
    # not shared. Reported only: it changes nothing about who may act.
    tenant_tag_guard: str | None = None


# --- Golden paths and "my agents" -------------------------------------------------


class GoldenPathVersionInfo(BaseModel):
    version: str
    released: str  # YYYY-MM-DD
    supported_until: str | None = None  # YYYY-MM-DD, the last day of support; null: no end of support is published
    # "not_released" before the release date. From then on: "unsupported" once supported_until has
    # passed; else "deprecated" when the catalog flags it; else "supported".
    status: Literal["supported", "deprecated", "unsupported", "not_released"]
    # The version of this path that was released last. Never one that is not released yet, so a
    # path whose versions are all announced for later has none.
    latest: bool = False
    # Days until the end of support, 0 on its last day. Null when no end is published, when it
    # has passed, and for a version that is not released yet.
    days_left: int | None = None
    notes: str = ""
    agents: int = 0  # agents the caller reads that declare this version


class GoldenPathInfo(BaseModel):
    name: str  # the value a registration puts in golden_path.name
    title: str
    framework: str
    kind: str  # the --kind of "agenticai init"
    best_fit: str
    directory: str
    versions: list[GoldenPathVersionInfo] = Field(default_factory=list)


class GoldenPathDeclared(BaseModel):
    """What a registration declares, as written. Either part can be empty in a record that names only one."""

    name: str = ""
    version: str = ""


class GoldenPathUnlisted(BaseModel):
    agent_id: str
    name: str
    declared: GoldenPathDeclared


class GoldenPathAdoption(BaseModel):
    """How the agents the caller reads spread over the support classes.

    Agents whose obligations are closed (a retired registration with nothing
    deployed) are not counted anywhere here.
    """

    agents_total: int = 0
    # supported, deprecated, unsupported, not_released, not_in_catalog, not_declared: every class is present.
    by_class: dict[str, int] = Field(default_factory=dict)
    on_supported_version: int = 0  # supported + deprecated
    share_of_all_pct: float | None = None  # of agents_total, one decimal; null when there is no agent
    # Of the agents that declare a golden path (every class but not_declared); null when none does.
    share_of_declared_pct: float | None = None
    # The agents that declare a golden path or a version the catalog does not list: at most 50.
    not_in_catalog: list[GoldenPathUnlisted] = Field(default_factory=list)


class GoldenPathCatalog(BaseModel):
    generated_at: str
    paths: list[GoldenPathInfo] = Field(default_factory=list)
    adoption: GoldenPathAdoption = Field(default_factory=GoldenPathAdoption)
    # What a registration, or the pipeline that publishes the record, states. It is not verified
    # against the image that is deployed.
    basis: Literal["declared"] = "declared"
    warnings: list[str] = Field(default_factory=list)
    # The catalog is the same for everyone. The adoption counts are those of this scope.
    read_scope: ReadScopeInfo = Field(default_factory=ReadScopeInfo)


class MyAgentPipeline(BaseModel):
    """The newest execution of the Workload pipeline of an agent's cell, or why there is none to show.

    ``no_cell``: no configured cell has this agent's tenant, agent id and
    environment. ``no_pipeline_configured``: its cell names no pipeline.
    ``no_executions``: the pipeline has none. ``unreadable``: the list of
    executions, or the actions of the newest one, could not be read, and
    ``error_code`` holds the error code and nothing else.
    """

    state: Literal["ok", "no_cell", "no_pipeline_configured", "no_executions", "unreadable"]
    error_code: str | None = None
    pipeline_name: str | None = None  # absent for no_cell and no_pipeline_configured
    execution_id: str | None = None
    status: str | None = None  # the pipeline service's own word, for example Succeeded or InProgress
    # The status of the EvaluationGate action in that execution. Null when the action did not run
    # in it. An execution whose actions could not be read is "unreadable", never this.
    evaluation_gate_status: str | None = None
    started_at: str | None = None
    source_revision: str | None = None
    source_summary: str | None = None  # the beginning of the revision's summary: at most 200 characters


class MyAgent(BaseModel):
    agent_id: str
    name: str
    tenant_id: str | None = None
    environment: str | None = None
    lifecycle_state: str
    inventory_state: str
    risk_level: str
    contained: bool | None = None  # null: not known
    golden_path: GoldenPathDeclared | None = None  # null: no registration, or one that declares none
    # As Agent.golden_path_support: null when it does not apply (obligations closed) or the
    # catalog of this deployment could not be read.
    golden_path_support: str | None = None
    pipeline: MyAgentPipeline


class MyAgentsMatch(BaseModel):
    groups: list[str] = Field(default_factory=list)  # the caller's groups, as the token carries them
    tenants: list[str] = Field(default_factory=list)  # the tenants those groups hold by name, sorted


class MyAgents(BaseModel):
    """The agents among those the caller reads that are the caller's own. A filter, not an access rule."""

    matched_by: MyAgentsMatch
    agents: list[MyAgent] = Field(default_factory=list)  # at most 50, by name
    truncated: bool = False  # more agents match than are listed
    note: str
    read_scope: ReadScopeInfo = Field(default_factory=ReadScopeInfo)


# --- Effective access per tool, and the pre-promotion check -----------------------


class ToolAccessReason(BaseModel):
    code: str  # stable, for tests and support
    text: str  # a sentence to show; it names no account


class ToolAccess(BaseModel):
    """One tool of one Tool Gateway, as the gateway's policy engine decides a call from one agent."""

    tool_name: str
    # The action a policy names for the tool: <target>___<tool>. Null when the target does not
    # list its tools, and on a gateway of a tenant the caller does not hold.
    qualified_name: str | None = None
    tool_id: str | None = None  # the tool's id in the tools catalog, when it has a record there
    target_name: str | None = None
    target_status: str | None = None
    # "approved", "deprecated", another record status in lower case, or "not_registered".
    catalogue: str | None = None
    # Whether the agent's registration lists the tool among its subscribed tools. Null: no registration.
    declared: bool | None = None
    # "permit" (a policy permits the action), "conditional" (only for users in the groups named),
    # "no_permit", "not_analysed" (the engine holds a policy this analysis does not read, so nothing
    # is concluded) or "not_evaluated" (no policy was looked at).
    policy: str
    policy_ids: list[str] = Field(default_factory=list)
    # Whom the permits name: "runtime_role" (the role the agent's Runtime runs as), "any_oauth_user",
    # "oauth_groups", "none" (nobody this agent is) or "unknown".
    principal_match: str = "unknown"
    groups: list[str] = Field(default_factory=list)  # with "oauth_groups"
    # What the policy engine does with a call today: "allowed", "conditional", "denied",
    # "allowed_unenforced" (no policy engine, or one that only logs: nothing is blocked) or "unknown".
    effective: str
    # While the engine only logs: what it would decide if it enforced. "allowed", "conditional",
    # "denied" or "unknown". Null in every other mode.
    would_be: str | None = None
    reasons: list[ToolAccessReason] = Field(default_factory=list)


class GatewayToolAccess(BaseModel):
    mcp_id: str
    mcp_name: str
    link_source: str | None = None  # how the agent is linked to the gateway: registry | runtime_env | tags
    # "none" | "log_only" | "enforce", or "unknown" for a gateway that no reader read.
    enforcement_mode: str
    engine_id: str | None = None  # null without a policy engine, and on a gateway the caller does not hold
    tools: list[ToolAccess] = Field(default_factory=list)
    # Tool ids the registration lists that no tool of the gateway carries. Empty when what the
    # gateway serves is not known to the caller.
    declared_not_deployed: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class AgentToolAccess(BaseModel):
    """What the policy engine of each linked Tool Gateway decides for one agent. One layer, not a full evaluation."""

    agent_id: str
    evaluated_at: str
    # False when the role the agent's Runtime runs as is not known: no permit that names a role
    # can then be matched to the agent.
    runtime_role_known: bool = False
    gateways: list[GatewayToolAccess] = Field(default_factory=list)
    # The layers that also decide a call and that this analysis does not look at. Always present.
    not_evaluated: list[str] = Field(default_factory=list)


class PromotionTotals(BaseModel):
    """Decision counts of the window, summed over the tools and both operations."""

    allow: int = 0
    deny: int = 0
    no_determining_policy: int = 0  # requests denied because no policy applied
    # Requests that at least one policy could not be evaluated for. Null when the metric is
    # published in a way this check does not read; a warning then says so.
    mismatch_errors: int | None = 0


class PromotionToolRow(BaseModel):
    tool_name: str  # as the decision metrics name it: <target>___<tool>
    operation: str  # the policy engine's own word: AuthorizeAction | PartiallyAuthorizeActions
    allow: int = 0
    deny: int = 0
    no_determining_policy: int = 0
    listed: bool = True  # false for a tool name the gateway's targets do not list


class PromotionSources(BaseModel):
    metrics: str  # "ok" | "not_readable"
    # Per-decision detail from traces is not read: always "none".
    spans: str = "none"


class PromotionCheck(BaseModel):
    """What a policy engine that only logs decided in a window, read from its decision metrics.

    The metrics name no caller, so the check states counts and a person
    decides. ``clean`` says that no decision of the window was a denial: it
    covers the requests that were made, and no others.
    """

    gateway_id: str
    engine_id: str | None = None  # null without a policy engine, and on a gateway the caller does not hold
    mode: str  # the gateway's policy mode when the check was made: none | log_only | enforce | unknown
    # {"from": ..., "to": ..., "days": n}: whole hours, in UTC. Null when no window was read.
    window: dict[str, str | int] | None = None
    # "not_applicable": the engine does not only log. "not_readable": the decisions could not be
    # read, and a warning says why. "no_traffic": the window holds no decision on a single action
    # (operation AuthorizeAction). "would_deny": at least one decision was a denial. "clean": none was.
    verdict: str
    totals: PromotionTotals | None = None  # null when nothing was read
    tools: list[PromotionToolRow] = Field(default_factory=list)  # one row for each tool and operation
    tools_not_exercised: list[str] = Field(default_factory=list)  # listed tools with no decision in the window
    sources: PromotionSources | None = None  # null when nothing was asked of any source
    # SHA-256 of the check as canonical JSON, without this field. Set when the decisions were
    # read, so that two people can tell whether they looked at the same check.
    check_sha256: str | None = None
    warnings: list[str] = Field(default_factory=list)
