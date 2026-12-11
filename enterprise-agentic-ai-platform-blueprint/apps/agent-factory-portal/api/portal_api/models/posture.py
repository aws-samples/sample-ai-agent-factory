# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Response models of the security posture, data access and shared-account reads.

Every field is always present. What does not apply, was not read, or is not
shown to the caller's role is null or empty, and the document says which:
``readable`` and ``detail`` for the whole answer, ``state`` and ``detail``
for a source, ``details_shown`` for what the caller's role is sent.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from portal_api.models.portal import ReadScopeInfo

# --- security posture ------------------------------------------------------------------------------


class PostureItem(BaseModel):
    """One finding a source holds about the agent. Its id, type, title, severity and status: never its body."""

    id: str | None = None
    type: str | None = None  # the source's own type: a GuardDuty finding type, a control id
    title: str | None = None
    severity: str | None = None  # critical | high | medium | low | informational; null when the source rates nothing
    status: str | None = None  # the source's own status word, as recorded
    updated_at: str | None = None
    matched_on: str | None = None  # execution_role | runtime | container_image


class PostureSource(BaseModel):
    """One security service of the agent's account: whether it could be read, and what it holds about the agent."""

    source: str  # guardduty | security_hub | inspector | access_analyzer | config
    state: str  # enabled | not_enabled | not_granted | not_readable | not_applicable
    # Why the state is what it is. With not_readable it is the error code alone, or a sentence.
    # With enabled it says what the read covers: for guardduty that one Region was read, for
    # access_analyzer which zone of trust the analyzer has.
    detail: str | None = None
    # guardduty: {"ai_protection": "enabled" | "not_enabled"}. Null for the other sources.
    features: dict[str, str] | None = None
    # Findings about this agent, per severity for guardduty, security_hub and inspector, zeros
    # included; "external_access" for access_analyzer; "non_compliant" for config. Null when
    # nothing was counted: the source is not enabled, or no control or rule has evaluated the Runtime.
    counts: dict[str, int] | None = None
    # More exists for this agent than was read, or may exist: the counts and the list can be
    # incomplete. Nothing here says that what was read is the most severe part: that holds for
    # inspector, and for guardduty only when the agent's role was among those that were asked for.
    truncated: bool = False
    # security_hub: how many controls hold a finding on the Runtime. config: how many rules
    # evaluated it (its items are the result of every one of them, the compliant ones too).
    evaluated: int | None = None
    # guardduty: the account's other unarchived findings of the window, which do not name this
    # agent's role. A finding about the role of an agent the caller does not read is not counted.
    # Null when the account's total is not known, or more findings exist than were read.
    account_findings_not_attributed: int | None = None
    items: list[PostureItem] = Field(default_factory=list)  # empty for a role that is not shown detail


class PostureRuntime(BaseModel):
    """What the posture read knows of the agent's Runtime itself."""

    role_arn: str | None = None  # only for a role that is shown detail
    # How many other Runtimes, among the agents the caller reads, run as the same role. Null when
    # the role is not known.
    role_shared_with: int | None = None
    artifact: str | None = None  # code | container
    container_image: str | None = None  # only for a container Runtime, and for a role that is shown detail
    network_mode: str | None = None  # PUBLIC | VPC
    # A statement of the Runtime's resource policy allows every principal without a condition.
    # What that means depends on who authorizes a caller: see ``inbound_authorizer``.
    resource_policy_public: bool | None = None
    # AWS_IAM | CUSTOM_JWT; null when it was not read. With AWS_IAM the resource policy is what
    # lets a principal of another account in, and a statement for every principal is a risk
    # reason. With CUSTOM_JWT the service requires "*" as the principal of every statement and
    # checks the caller's token before it evaluates the policy, so such a statement opens nothing.
    inbound_authorizer: str | None = None


class AgentPosture(BaseModel):
    agent_id: str
    assessed_at: str | None = None  # when the sources were read; a finding cleared since can still be listed
    readable: bool = False  # false: nothing could be read for this agent, and detail says why
    detail: str | None = None
    details_shown: bool = False  # the caller's role is sent items, role_arn and container_image
    runtime: PostureRuntime | None = None
    sources: list[PostureSource] = Field(default_factory=list)


class FleetPostureAccount(BaseModel):
    """One account and Region the portal reads agents in, and which of its security services could be read."""

    account_alias: str | None = None
    account_id: str
    region: str
    # The portal's configuration says that a cell of this account and Region granted the posture
    # reads, so they were asked for. It does not say that the cell's reader holds them: a cell
    # that has not deployed the grant shows as sources that are not_readable, with the error code
    # in source_details.
    granted: bool = False
    sources: dict[str, str] = Field(default_factory=dict)  # source -> state
    # source -> why its state is what it is, for a source that is not_enabled or not_readable: a
    # sentence, or the AWS error code alone. Null for every other state, and for inspector unless
    # none of its reads could be made (its state is otherwise worked out image by image).
    source_details: dict[str, str | None] = Field(default_factory=dict)
    ai_protection: str | None = None  # enabled | not_enabled; null when GuardDuty was not read
    # Unarchived GuardDuty findings of the window that name the role of an agent the caller reads here.
    findings_attributed: int | None = None
    # The account's unarchived findings of the window that name no agent's role. Null when the
    # account's total is not known, or more findings exist than were read.
    findings_not_attributed: int | None = None


class FleetPosture(BaseModel):
    generated_at: str
    accounts: list[FleetPostureAccount] = Field(default_factory=list)
    read_scope: ReadScopeInfo = Field(default_factory=ReadScopeInfo)


# --- data access -----------------------------------------------------------------------------------


class DeclaredData(BaseModel):
    data_classification: str | None = None  # public | internal | confidential | restricted
    memory_id: str | None = None
    registered: bool = False  # false: the agent has no registration, so nothing is declared


class DataStore(BaseModel):
    kind: str  # s3_bucket | knowledge_base | memory | dynamodb_table | secret
    resource: str | None = None  # the store's ARN
    access: str | None = None  # read | write | read_write
    conditional: bool = False  # granted only under a condition, which was not evaluated
    label: str | None = None  # "code_artifact": the bucket of the Runtime's own code, part of no finding
    classification: str | None = None  # the store's classification tag; null when none was read
    declared: bool | None = None  # the registration names the store; null where it cannot name one


class ObservedMemory(BaseModel):
    memory_id: str | None = None
    resource: str | None = None
    declared: bool | None = None
    granted: bool | None = None
    customer_managed_key: bool | None = None  # null: its encryption was not read
    event_expiry_days: int | None = None
    strategies: int | None = None
    classification: str | None = None


class SensitiveInformation(BaseModel):
    pii_entity_types: int = 0
    blocked: int = 0
    anonymized: int = 0
    regexes: int = 0


class ObservedGuardrail(BaseModel):
    # named | none, or a word that detail explains: inference_gateway | not_attributable | not_readable.
    state: str
    count: int | None = None
    detail: str | None = None
    # With state "named": null when every named guardrail was read and none holds such a policy.
    sensitive_information: SensitiveInformation | None = None


class ObservedData(BaseModel):
    basis: str
    role_arn: str | None = None  # only for a role that is shown detail
    policies_read: int | None = None
    policies_truncated: bool = False
    unbounded: list[str] = Field(default_factory=list)  # the kinds of which every store is allowed
    stores: list[DataStore] = Field(default_factory=list)  # only for a role that is shown detail
    counts: dict[str, int] = Field(default_factory=dict)  # stores per kind, for every role
    memory: list[ObservedMemory] = Field(default_factory=list)
    guardrail: ObservedGuardrail | None = None


class DataFindingModel(BaseModel):
    code: str
    severity: str
    detail: str


class AgentDataAccess(BaseModel):
    agent_id: str
    # When the role's policies, and the tags and settings of what they name, were read. That read
    # is kept for up to 900 seconds, so this is not the time of the request. With readable false:
    # when the answer was made.
    assessed_at: str | None = None
    readable: bool = False  # false: what the role can reach could not be read, and detail says why
    detail: str | None = None
    details_shown: bool = False  # the caller's role is sent role_arn and stores
    declared: DeclaredData = Field(default_factory=DeclaredData)
    observed: ObservedData | None = None  # null when nothing was read
    findings: list[DataFindingModel] = Field(default_factory=list)
    # What an empty findings list means. Null with readable false: nothing was read.
    #   complete        every comparison was made, and nothing but the standing limits applies
    #   partial         something was not read or not compared, and limits says what: no finding
    #                   was raised from what was read, which is not "no difference"
    #   not_registered  the agent has no registration, so nothing was compared with one; only a
    #                   reach that the role's policies do not bound is reported
    comparison: str | None = None
    limits: list[str] = Field(default_factory=list)  # what the comparison does not cover; on every answer


# --- accounts that several tenants share -------------------------------------------------------------


class TenantTagGuard(BaseModel):
    # verified: every statement of the guard is attached where it binds this account. It says that
    # and no more: what the guard itself does not close is in the API's README.
    # not_found: the policies were read and the guard is not there, or cannot bind this account.
    # unknown: it could not be checked.
    state: str  # verified | not_found | unknown
    checked_at: str
    policy_name: str | None = None  # with verified
    attached_to: str | None = None  # with verified: account | ou | root
    detail: str | None = None  # why it was not found, or why it could not be checked


class SharedAccount(BaseModel):
    account_id: str
    account_alias: str | None = None
    region: str
    # The tenants whose cells run there, in order, among the tenants the caller reads: always
    # more than one.
    tenants: list[str] = Field(default_factory=list)
    tenant_tag_guard: TenantTagGuard
