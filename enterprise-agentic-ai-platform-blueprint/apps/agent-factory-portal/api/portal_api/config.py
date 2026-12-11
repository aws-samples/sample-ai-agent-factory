# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Configuration for the Agent Factory Portal API.

Everything comes from environment variables set by infrastructure. Loading
fails closed: a missing or malformed required value raises ``ConfigError``,
which the application turns into a 500 with a reason that names the variable
(never its value). There is no fallback to sample or in-memory data.
"""

from __future__ import annotations

import json
import logging
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

PORTAL_ROLES: tuple[str, ...] = (
    # Lowest to highest privilege. "Highest privilege wins" uses this order.
    "readonly",
    "developer",
    "finops",
    "approver",
    "sre",
    "security",
    "platform",
)

# Every pattern is ASCII only and is applied with ``fullmatch``: ``\d`` and ``\w`` would also match
# digits and letters of other scripts, and ``$`` would also match before a final line feed.
_ACCOUNT_ID = re.compile(r"[0-9]{12}", re.ASCII)
_REGION = re.compile(r"[a-z]{2}(-[a-z]+)+-[0-9]", re.ASCII)
_ROLE_ARN = re.compile(r"arn:aws[a-z-]{0,10}:iam::[0-9]{12}:role/[A-Za-z0-9_+=,.@/-]{1,512}", re.ASCII)
_SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", re.ASCII)
_ALARM_PREFIX = re.compile(r"[A-Za-z0-9_.\-/ ]{1,255}", re.ASCII)
_PIPELINE_NAME = re.compile(r"[A-Za-z0-9.@_-]{1,100}", re.ASCII)
_HTTPS_URL = re.compile(r"https://[A-Za-z0-9.-]{1,253}(:[0-9]{1,5})?(/[A-Za-z0-9._~/-]{0,512})?", re.ASCII)
_TABLE_NAME = re.compile(r"[A-Za-z0-9_.-]{3,255}", re.ASCII)
# An Amazon SQS queue URL, in the regional form the service returns.
_QUEUE_URL = re.compile(r"https://sqs\.[a-z0-9-]{1,30}\.amazonaws\.com(\.cn)?/[0-9]{12}/[A-Za-z0-9_-]{1,80}", re.ASCII)
_TENANT = re.compile(r"[a-z0-9][a-z0-9-]{0,62}", re.ASCII)
_EXTERNAL_ID = re.compile(r"[A-Za-z0-9_+=,.@:/-]{2,1224}", re.ASCII)
_MODEL_ID = re.compile(r"[A-Za-z0-9._:/-]{1,256}", re.ASCII)
# A tag key, as AWS accepts one. Narrower on purpose: it begins with a letter or a digit.
_TAG_KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9 _.:/=+@-]{0,127}", re.ASCII)
DEFAULT_DATA_CLASSIFICATION_TAG = "data-classification"


class ConfigError(Exception):
    """Required configuration is missing or malformed."""


@dataclass(frozen=True)
class Cell:
    """One Workstream cell the portal can read through its reader role."""

    tenant_id: str
    agent_id: str
    environment: str
    account_id: str
    region: str
    reader_role_arn: str
    application_id: str | None = None
    external_id: str | None = None
    alarm_name_prefix: str | None = None
    pipeline_name: str | None = None
    account_alias: str | None = None
    # Opt-in per cell: the role the containment function assumes (with the cell's external id).
    containment_role_arn: str | None = None
    # The role the background sweeper assumes in the cell (with the cell's external id). A role of
    # its own, which holds no resource policy write. Only a cell with a containment role has one.
    sweep_role_arn: str | None = None
    # Opt-in per cell: also look for session ids in the cell's spans. Off by default, because it
    # needs a Logs Insights query permission on the containment role, which can read span content.
    containment_spans: bool = False
    # Opt-in per cell: the cell granted its reader role the posture reads (the security services
    # of the account), and the data-access reads (the policies of a Runtime's role, and the
    # settings and tags of the stores they name). Off by default: the portal then asks the cell
    # for neither, and says "not granted". The grant is on the reader role, which the cells of
    # one account and Region share, so it counts for all of them once one of them declares it.
    posture: bool = False
    data_access: bool = False
    # Opt-in per account: the cell's account deployed the cost reader role. The read API is told
    # that as a flag and assumes nothing with it: it serves the snapshot the cost collector
    # stored. The role is of the account, so it counts for every cell of an account once one of
    # them declares it.
    cost: bool = False
    # The role the cost collector assumes in the cell's account (with the cell's external id).
    # Only the collector's configuration carries it.
    cost_role_arn: str | None = None
    # Opt-in per account: the fleet reader of the cell's account also trusts the two proposal
    # functions, so they may read the Workstream's Tool Gateways and their decision metrics to
    # check a proposed change. Only those two functions and the read function are told. Without
    # it the two functions hold no role for the account and ask it for nothing: a proposal that
    # needs such a check is refused, with the reason.
    proposal_checks: bool = False
    # The cell account's CloudWatch Omni domain, for linking out, and the Region it lives in.
    omni_domain_url: str | None = None
    omni_region: str | None = None

    @property
    def key(self) -> str:
        return f"{self.tenant_id}/{self.agent_id}/{self.environment}"

    @property
    def partition(self) -> str:
        """The AWS partition of the cell's account, as the ARN of its role spells it.

        The portal builds a Runtime's ARN from this, the cell's Region and the
        cell's account (``portal_api/arns.py``), and never takes the partition
        from a caller.
        """
        return (self.containment_role_arn or self.reader_role_arn).split(":", 2)[1]

    @property
    def scope(self) -> tuple[str, str, str, str | None]:
        """Cells that share account, region and reader role share one discovery pass."""
        return (self.account_id, self.region, self.reader_role_arn, self.external_id)

    @property
    def effective_alarm_prefix(self) -> str:
        # Blueprint convention (packages/observability alarms construct).
        return self.alarm_name_prefix or f"agenticai-{self.environment}-{self.tenant_id}-{self.agent_id}"


@dataclass(frozen=True)
class ModelEntry:
    model_id: str
    provider: str
    regions: tuple[str, ...]
    status: str


@dataclass(frozen=True)
class Settings:
    env: str
    registry_id: str
    registry_region: str
    cells: tuple[Cell, ...]
    identity_provider: str
    group_role_map: Mapping[str, str]
    guardrail_tag_key: str
    guardrail_tag_value: str
    model_allowlist: tuple[ModelEntry, ...]
    allowed_origins: tuple[str, ...] = ()
    cache_ttl_seconds: int = 30
    # Optional: a separate registry (manual approval) that holds the agent governance records.
    # Unset means one registry holds both tool and agent records.
    agent_registry_id: str | None = None
    # Optional: the organization-scoped discovery registry (auto-detected Runtimes and Gateways).
    discovery_registry_id: str | None = None
    # Optional: the owner groups that exist. An agent whose owner group is not among them is ownerless.
    owner_groups: tuple[str, ...] | None = None
    # An agent whose Runtime had no invocation for this many days is inactive.
    inactive_days: int = 30
    # Optional in the read API: only the registration history route needs the audit table.
    audit_table: str | None = None
    # Which tenants each group holds. In the read API it says which tenants the caller can
    # register for (``/users/me``) and, while reads are scoped by tenant, what the caller reads.
    group_tenant_map: Mapping[str, tuple[str, ...]] | None = None
    # "tenant": the developer, approver and readonly roles read only the tenants their groups
    # hold. "fleet": every mapped role reads everything. Scoped unless the deployment says otherwise.
    read_scope: str = "tenant"
    # The tag that names the data classification of a data store (an S3 bucket, a knowledge base,
    # an AgentCore Memory). Its value is compared, in any case, with the four classifications of
    # the registration schema; any other value counts as no classification.
    data_classification_tag: str = DEFAULT_DATA_CLASSIFICATION_TAG
    # Optional: the table the cost collector writes its snapshot to. The read API serves billed
    # cost from it and from nothing else. Unset means the cost feature is off, and it says so.
    cost_table: str | None = None
    # Release approval is switched on in this deployment: a function with a role of its own can
    # answer the production approval of the pipelines the cells name. Only then does the read API
    # read the state of a pipeline's stages (its role holds that read only then), and offer a
    # decision. Off unless the deployment says otherwise.
    release_approval: bool = False
    # Change proposals are switched on in this deployment: two functions with a role each record a
    # proposed change and a second person's decision on it. Only then does the read API serve
    # proposals and offer one. Off unless the deployment says otherwise.
    change_proposals: bool = False
    # How the read API verifies the caller's bearer token. None only in local development with
    # the header-based identity; inside AWS Lambda it is always set, or the configuration is refused.
    token: TokenSettings | None = None
    extra: Mapping[str, Any] = field(default_factory=dict)
    registry_get_interval_ms: int = 0
    registry_cache_table: str | None = None

    @property
    def effective_agent_registry_id(self) -> str:
        """The registry that holds agent governance records."""
        return self.agent_registry_id or self.registry_id

    def cell_for(self, tenant_id: str | None, agent_id: str | None, environment: str | None) -> Cell | None:
        for cell in self.cells:
            if (cell.tenant_id, cell.agent_id, cell.environment) == (tenant_id, agent_id, environment):
                return cell
        return None


def _required(env: Mapping[str, str], name: str) -> str:
    value = (env.get(name) or "").strip()
    if not value:
        raise ConfigError(f"{name} is not set")
    return value


def _json(env: Mapping[str, str], name: str, *, required: bool = True, default: Any = None) -> Any:
    raw = (env.get(name) or "").strip()
    if not raw:
        if required:
            raise ConfigError(f"{name} is not set")
        return default
    try:
        return json.loads(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} is not valid JSON") from exc


def _match(pattern: re.Pattern[str], value: Any, label: str) -> str:
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ConfigError(f"{label} is missing or malformed")
    return value


def _optional(pattern: re.Pattern[str], value: Any, label: str) -> str | None:
    if value is None or value == "":
        return None
    return _match(pattern, value, label)


def _partition(arn: str) -> str:
    return arn.split(":", 2)[1]


def _flag(value: Any, label: str) -> bool:
    """An optional boolean. Anything but true, false or absent is a configuration error."""
    if value is None:
        return False
    if not isinstance(value, bool):
        raise ConfigError(f"{label} must be true or false")
    return value


def _parse_cells(raw: Any) -> tuple[Cell, ...]:
    if not isinstance(raw, list):
        raise ConfigError("PORTAL_CELLS must be a JSON list")
    cells: list[Cell] = []
    seen: set[str] = set()
    for index, item in enumerate(raw):
        label = f"PORTAL_CELLS[{index}]"
        if not isinstance(item, dict):
            raise ConfigError(f"{label} must be an object")
        environment = item.get("environment")
        if environment not in ("nonprod", "prod"):
            raise ConfigError(f"{label}.environment must be nonprod or prod")
        cell = Cell(
            tenant_id=_match(_SLUG, item.get("tenantId"), f"{label}.tenantId"),
            agent_id=_match(_SLUG, item.get("agentId"), f"{label}.agentId"),
            environment=environment,
            account_id=_match(_ACCOUNT_ID, item.get("accountId"), f"{label}.accountId"),
            region=_match(_REGION, item.get("region"), f"{label}.region"),
            reader_role_arn=_match(_ROLE_ARN, item.get("readerRoleArn"), f"{label}.readerRoleArn"),
            application_id=_optional(_SLUG, item.get("applicationId"), f"{label}.applicationId"),
            external_id=_optional(_EXTERNAL_ID, item.get("externalId"), f"{label}.externalId"),
            alarm_name_prefix=_optional(_ALARM_PREFIX, item.get("alarmNamePrefix"), f"{label}.alarmNamePrefix"),
            pipeline_name=_optional(_PIPELINE_NAME, item.get("pipelineName"), f"{label}.pipelineName"),
            account_alias=_optional(_SLUG, item.get("accountAlias"), f"{label}.accountAlias"),
            containment_role_arn=_optional(_ROLE_ARN, item.get("containmentRoleArn"), f"{label}.containmentRoleArn"),
            sweep_role_arn=_optional(_ROLE_ARN, item.get("sweepRoleArn"), f"{label}.sweepRoleArn"),
            containment_spans=_flag(item.get("containmentSpans"), f"{label}.containmentSpans"),
            posture=_flag(item.get("posture"), f"{label}.posture"),
            data_access=_flag(item.get("dataAccess"), f"{label}.dataAccess"),
            cost=_flag(item.get("cost"), f"{label}.cost"),
            cost_role_arn=_optional(_ROLE_ARN, item.get("costRoleArn"), f"{label}.costRoleArn"),
            proposal_checks=_flag(item.get("proposalChecks"), f"{label}.proposalChecks"),
            omni_domain_url=_optional(_HTTPS_URL, item.get("omniDomainUrl"), f"{label}.omniDomainUrl"),
            omni_region=_optional(_REGION, item.get("omniRegion"), f"{label}.omniRegion"),
        )
        if cell.cost_role_arn and f":{cell.account_id}:" not in cell.cost_role_arn:
            raise ConfigError(f"{label}.costRoleArn is not in the cell account")
        if cell.cost_role_arn and _partition(cell.cost_role_arn) != _partition(cell.reader_role_arn):
            raise ConfigError(f"{label}.costRoleArn is not in the partition of readerRoleArn")
        if cell.cost_role_arn and cell.cost_role_arn in (
            cell.reader_role_arn,
            cell.containment_role_arn,
            cell.sweep_role_arn,
        ):
            # The cost reader is a role of its own: no other role of a cell holds a billing read.
            raise ConfigError(f"{label}.costRoleArn must not be another role of the cell")
        if cell.containment_role_arn and f":{cell.account_id}:" not in cell.containment_role_arn:
            raise ConfigError(f"{label}.containmentRoleArn is not in the cell account")
        if cell.containment_role_arn and _partition(cell.containment_role_arn) != _partition(cell.reader_role_arn):
            raise ConfigError(f"{label}.containmentRoleArn is not in the partition of readerRoleArn")
        if cell.sweep_role_arn and not cell.containment_role_arn:
            raise ConfigError(f"{label}.sweepRoleArn needs containmentRoleArn")
        if cell.sweep_role_arn and f":{cell.account_id}:" not in cell.sweep_role_arn:
            raise ConfigError(f"{label}.sweepRoleArn is not in the cell account")
        if cell.sweep_role_arn and _partition(cell.sweep_role_arn) != _partition(cell.reader_role_arn):
            raise ConfigError(f"{label}.sweepRoleArn is not in the partition of readerRoleArn")
        if cell.sweep_role_arn and cell.sweep_role_arn == cell.containment_role_arn:
            # The sweeper has a role of its own so that it cannot write a resource policy.
            raise ConfigError(f"{label}.sweepRoleArn must not be the role named by containmentRoleArn")
        if cell.containment_spans and not cell.containment_role_arn:
            raise ConfigError(f"{label}.containmentSpans needs containmentRoleArn")
        if f":{cell.account_id}:" not in cell.reader_role_arn:
            raise ConfigError(f"{label}.readerRoleArn is not in the cell account")
        if cell.key in seen:
            raise ConfigError(f"{label} duplicates another cell")
        seen.add(cell.key)
        cells.append(cell)
    return tuple(cells)


def _parse_role_map(raw: Any) -> dict[str, str]:
    if not isinstance(raw, dict) or not raw:
        raise ConfigError("PORTAL_GROUP_ROLE_MAP must be a non-empty JSON object")
    result: dict[str, str] = {}
    for group, role in raw.items():
        if not isinstance(group, str) or not group or role not in PORTAL_ROLES:
            raise ConfigError("PORTAL_GROUP_ROLE_MAP maps a group to an unknown role")
        result[group] = role
    return result


_GEO_PREFIXES = ("us", "eu", "apac", "global", "us-gov", "au", "jp", "ca")


def provider_of(model_id: str) -> str:
    """Provider segment of a Bedrock model or inference-profile id."""
    parts = model_id.split(".")
    if len(parts) > 1 and parts[0] in _GEO_PREFIXES:
        parts = parts[1:]
    return parts[0] if len(parts) > 1 else "unknown"


def _parse_models(raw: Any, default_regions: tuple[str, ...]) -> tuple[ModelEntry, ...]:
    if not isinstance(raw, list):
        raise ConfigError("PORTAL_MODEL_ALLOWLIST must be a JSON list")
    entries: list[ModelEntry] = []
    for index, item in enumerate(raw):
        label = f"PORTAL_MODEL_ALLOWLIST[{index}]"
        if isinstance(item, str):
            item = {"modelId": item}
        if not isinstance(item, dict):
            raise ConfigError(f"{label} must be a string or an object")
        model_id = item.get("modelId") or item.get("model_id")
        if not isinstance(model_id, str) or not _MODEL_ID.fullmatch(model_id):
            raise ConfigError(f"{label}.modelId is missing or malformed")
        regions = item.get("regions") or list(default_regions)
        if not isinstance(regions, list) or not all(isinstance(r, str) and _REGION.fullmatch(r) for r in regions):
            raise ConfigError(f"{label}.regions is malformed")
        provider = item.get("provider") or provider_of(model_id)
        status = item.get("status") or "approved"
        if not isinstance(provider, str) or not isinstance(status, str):
            raise ConfigError(f"{label} provider and status must be strings")
        entries.append(ModelEntry(model_id=model_id, provider=provider, regions=tuple(regions), status=status))
    return tuple(entries)


def _parse_owner_groups(env: Mapping[str, str]) -> tuple[str, ...] | None:
    raw = _json(env, "PORTAL_OWNER_GROUPS", required=False, default=None)
    if raw is None:
        return None
    if not isinstance(raw, list) or not all(isinstance(g, str) and g for g in raw):
        raise ConfigError("PORTAL_OWNER_GROUPS must be a JSON list of group names")
    return tuple(raw)


def _parse_inactive_days(env: Mapping[str, str]) -> int:
    raw = (env.get("PORTAL_INACTIVE_DAYS") or "30").strip()
    try:
        days = int(raw)
    except ValueError as exc:
        raise ConfigError("PORTAL_INACTIVE_DAYS must be an integer") from exc
    if not 1 <= days <= 365:
        raise ConfigError("PORTAL_INACTIVE_DAYS must be between 1 and 365")
    return days


READ_SCOPES = ("tenant", "fleet")


def _parse_read_scope(env: Mapping[str, str]) -> str:
    """``PORTAL_READ_SCOPE``. Unset means ``tenant``: a deployment that says nothing is scoped."""
    value = (env.get("PORTAL_READ_SCOPE") or "").strip()
    if not value:
        return "tenant"
    if value not in READ_SCOPES:
        raise ConfigError("PORTAL_READ_SCOPE must be tenant or fleet")
    return value


def _parse_classification_tag(env: Mapping[str, str]) -> str:
    """``PORTAL_DATA_CLASSIFICATION_TAG``. Unset means ``data-classification``."""
    value = (env.get("PORTAL_DATA_CLASSIFICATION_TAG") or "").strip()
    if not value:
        return DEFAULT_DATA_CLASSIFICATION_TAG
    if not _TAG_KEY.fullmatch(value) or value.lower().startswith("aws:"):
        raise ConfigError("PORTAL_DATA_CLASSIFICATION_TAG must be a tag key that does not begin with aws:")
    return value


# What the stack sets a feature's variable to while the feature is on. It leaves the variable
# out otherwise: an absent variable is how a function knows that a feature is off.
FEATURE_ON = "true"


def _feature(env: Mapping[str, str], name: str) -> bool:
    """An opt-in of the deployment: ``true`` switches it on; unset, empty or ``false`` leaves it off.

    Nothing else is accepted: a word that only looks like "on" is a
    configuration error, never a feature that is silently off or on.
    """
    value = (env.get(name) or "").strip()
    if value in ("", "false"):
        return False
    if value != FEATURE_ON:
        raise ConfigError(f"{name} must be true or false, or not set")
    return True


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    """Parse and validate the environment. Raises ``ConfigError`` on any problem."""
    env = os.environ if env is None else env

    portal_env = _required(env, "PORTAL_ENV")
    if portal_env not in ("nonprod", "prod"):
        raise ConfigError("PORTAL_ENV must be nonprod or prod")

    provider = _required(env, "PORTAL_IDENTITY_PROVIDER")
    if provider not in ("cognito", "entra"):
        raise ConfigError("PORTAL_IDENTITY_PROVIDER must be cognito or entra")

    registry_id = _match(_SLUG, _required(env, "PORTAL_REGISTRY_ID"), "PORTAL_REGISTRY_ID")
    registry_region = _match(_REGION, _required(env, "PORTAL_REGISTRY_REGION"), "PORTAL_REGISTRY_REGION")
    cells = _parse_cells(_json(env, "PORTAL_CELLS"))
    role_map = _parse_role_map(_json(env, "PORTAL_GROUP_ROLE_MAP"))

    default_regions = tuple(sorted({registry_region, *(c.region for c in cells)}))
    models = _parse_models(_json(env, "PORTAL_MODEL_ALLOWLIST"), default_regions)

    origins = _json(env, "PORTAL_ALLOWED_ORIGINS", required=False, default=[])
    if not isinstance(origins, list) or not all(isinstance(o, str) for o in origins):
        raise ConfigError("PORTAL_ALLOWED_ORIGINS must be a JSON list of strings")
    if "*" in origins:
        raise ConfigError("PORTAL_ALLOWED_ORIGINS must list explicit origins")

    ttl_raw = (env.get("PORTAL_CACHE_TTL_SECONDS") or "30").strip()
    try:
        ttl = int(ttl_raw)
    except ValueError as exc:
        raise ConfigError("PORTAL_CACHE_TTL_SECONDS must be an integer") from exc
    if not 0 <= ttl <= 3600:
        raise ConfigError("PORTAL_CACHE_TTL_SECONDS must be between 0 and 3600")

    try:
        registry_get_interval_ms = int(env.get("PORTAL_REGISTRY_GET_INTERVAL_MS", "0"))
    except ValueError as exc:
        raise ConfigError("PORTAL_REGISTRY_GET_INTERVAL_MS must be an integer") from exc
    if not 0 <= registry_get_interval_ms <= 1000:
        raise ConfigError("PORTAL_REGISTRY_GET_INTERVAL_MS must be between 0 and 1000")

    # The guardrail tag is optional: with no key, every guardrail in the account and Region is listed.
    tag_key = (env.get("PORTAL_GUARDRAIL_TAG_KEY") or "").strip()
    tag_value = (env.get("PORTAL_GUARDRAIL_TAG_VALUE") or "").strip()
    if tag_value and not tag_key:
        raise ConfigError("PORTAL_GUARDRAIL_TAG_VALUE is set but PORTAL_GUARDRAIL_TAG_KEY is not")
    if tag_key and not tag_value:
        raise ConfigError("PORTAL_GUARDRAIL_TAG_KEY is set but PORTAL_GUARDRAIL_TAG_VALUE is not")

    return Settings(
        env=portal_env,
        registry_id=registry_id,
        registry_region=registry_region,
        cells=cells,
        identity_provider=provider,
        group_role_map=role_map,
        guardrail_tag_key=tag_key,
        guardrail_tag_value=tag_value,
        model_allowlist=models,
        allowed_origins=tuple(origins),
        cache_ttl_seconds=ttl,
        registry_get_interval_ms=registry_get_interval_ms,
        registry_cache_table=_optional(
            _TABLE_NAME, (env.get("PORTAL_REGISTRY_CACHE_TABLE") or "").strip(), "PORTAL_REGISTRY_CACHE_TABLE"
        ),
        agent_registry_id=_optional(
            _SLUG, (env.get("PORTAL_AGENT_REGISTRY_ID") or "").strip(), "PORTAL_AGENT_REGISTRY_ID"
        ),
        owner_groups=_parse_owner_groups(env),
        inactive_days=_parse_inactive_days(env),
        discovery_registry_id=_optional(
            _SLUG, (env.get("PORTAL_DISCOVERY_REGISTRY_ID") or "").strip(), "PORTAL_DISCOVERY_REGISTRY_ID"
        ),
        audit_table=_optional(_TABLE_NAME, env.get("PORTAL_AUDIT_TABLE", "").strip(), "PORTAL_AUDIT_TABLE"),
        group_tenant_map=(
            _parse_tenant_map(_json(env, "PORTAL_GROUP_TENANT_MAP"), role_map)
            if (env.get("PORTAL_GROUP_TENANT_MAP") or "").strip()
            else None
        ),
        read_scope=_parse_read_scope(env),
        data_classification_tag=_parse_classification_tag(env),
        cost_table=_optional(_TABLE_NAME, (env.get("PORTAL_COST_TABLE") or "").strip(), "PORTAL_COST_TABLE"),
        release_approval=_feature(env, "PORTAL_RELEASE_APPROVAL"),
        change_proposals=_feature(env, "PORTAL_CHANGE_PROPOSALS"),
        # The read API verifies the caller's token itself, like the action functions: a role read
        # from the invocation event would be whatever a direct invoker wrote there.
        token=_parse_token_settings(env, provider),
    )


_CONFIG_KEYS = (
    "PORTAL_ENV",
    "PORTAL_REGISTRY_ID",
    "PORTAL_REGISTRY_REGION",
    "PORTAL_CELLS",
    "PORTAL_IDENTITY_PROVIDER",
    "PORTAL_GROUP_ROLE_MAP",
    "PORTAL_GUARDRAIL_TAG_KEY",
    "PORTAL_GUARDRAIL_TAG_VALUE",
    "PORTAL_MODEL_ALLOWLIST",
    "PORTAL_ALLOWED_ORIGINS",
    "PORTAL_CACHE_TTL_SECONDS",
    "PORTAL_REGISTRY_GET_INTERVAL_MS",
    "PORTAL_REGISTRY_CACHE_TABLE",
    "PORTAL_AUDIT_TABLE",
    "PORTAL_AGENT_REGISTRY_ID",
    "PORTAL_DISCOVERY_REGISTRY_ID",
    "PORTAL_OWNER_GROUPS",
    "PORTAL_INACTIVE_DAYS",
    "PORTAL_GROUP_TENANT_MAP",
    "PORTAL_READ_SCOPE",
    "PORTAL_DATA_CLASSIFICATION_TAG",
    "PORTAL_COST_TABLE",
    "PORTAL_COST_REFRESH_HOURS",
    "PORTAL_BILLING_READER_ROLE_ARN",
    "PORTAL_BILLING_READER_EXTERNAL_ID",
    "PORTAL_RELEASE_APPROVAL",
    "PORTAL_CHANGE_PROPOSALS",
    "PORTAL_ACTION_ROLE",
    "PORTAL_SWEEP_QUEUE_URL",
    "PORTAL_JWT_ISSUER",
    "PORTAL_JWT_AUDIENCE",
    "PORTAL_JWT_TOKEN_USE",
    "PORTAL_JWKS_URL",
)
_cached: tuple[tuple[str | None, ...], Settings] | None = None


def get_settings() -> Settings:
    """Settings for the current environment, parsed once per distinct environment snapshot."""
    global _cached
    snapshot = tuple(os.environ.get(key) for key in _CONFIG_KEYS)
    if _cached is not None and _cached[0] == snapshot:
        return _cached[1]
    try:
        settings = load_settings()
    except ConfigError as exc:
        logger.error("Portal configuration rejected: %s", exc)
        raise
    _cached = (snapshot, settings)
    return settings


# The release approval function's part. It answers the production approval of a Workload pipeline.
RELEASE_APPROVER_ROLE = "release-approver"
# The two parts of change proposals. The proposer function records a proposed change and its
# withdrawal; the change approver function records a second person's decision on it. Two
# functions with a role each: neither role can write what the other records.
PROPOSER_ROLE = "proposer"
CHANGE_APPROVER_ROLE = "change-approver"
ACTION_ROLES = ("registrar", "approver", "containment", RELEASE_APPROVER_ROLE, PROPOSER_ROLE, CHANGE_APPROVER_ROLE)
ACTION_ROLES_SAID = "registrar, approver, containment, release-approver, proposer or change-approver"
ALL_TENANTS = "*"  # same marker as portal_api.authorities.ALL_TENANTS
# The roles whose group may be mapped to "*" in the tenant map.
ALL_TENANTS_ROLES = ("platform", "readonly")

_COGNITO_ISSUER = re.compile(
    r"https://cognito-idp\.[a-z0-9-]{1,30}\.amazonaws\.com(\.cn)?/[A-Za-z0-9-]{1,30}_[A-Za-z0-9]{1,60}", re.ASCII
)
_AUDIENCE = re.compile(r"[\x21-\x7e]{1,256}", re.ASCII)
# The hosts a Microsoft Entra ID key set may be read from. Whoever signs with a key published at
# the configured address is believed, so the address is not free: it must be the key set of the
# issuer's own tenant on one of these hosts. A national cloud is added here, in this one place.
ENTRA_KEY_HOSTS: tuple[str, ...] = ("login.microsoftonline.com",)
_ENTRA_TENANT = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
# The two forms of an Entra issuer: of version 2.0 tokens, and of version 1.0 tokens.
_ENTRA_ISSUER = re.compile(
    rf"https://(?:login\.microsoftonline\.com/(?P<v2>{_ENTRA_TENANT})/v2\.0|sts\.windows\.net/(?P<v1>{_ENTRA_TENANT})/)",
    re.ASCII,
)
_TOKEN_VARIABLES = ("PORTAL_JWT_ISSUER", "PORTAL_JWT_AUDIENCE", "PORTAL_JWT_TOKEN_USE", "PORTAL_JWKS_URL")
_VERIFIES = "the portal's functions verify the caller's token themselves"


@dataclass(frozen=True)
class TokenSettings:
    """What a function needs to verify the caller's bearer token (``portal_api/identity/verify.py``)."""

    provider: str  # cognito | entra
    issuer: str  # compared exactly with the token's iss
    audiences: tuple[str, ...]  # accepted app client ids or audiences
    token_use: str  # id | access; Cognito only
    jwks_url: str  # where the issuer publishes its signing keys


def _parse_token_settings(env: Mapping[str, str], provider: str) -> TokenSettings | None:
    """The token settings of the read API or of an action function. Required, so a function without them answers 500.

    The one exception is local development: with ``PORTAL_DEV_AUTH`` on (which
    is impossible inside AWS Lambda) and none of the variables set, there is
    nothing to verify against and the header-based identity is the only one.
    """
    if dev_auth_enabled(env) and not any((env.get(name) or "").strip() for name in _TOKEN_VARIABLES):
        return None
    issuer = (env.get("PORTAL_JWT_ISSUER") or "").strip()
    if not issuer:
        raise ConfigError(f"PORTAL_JWT_ISSUER is not set: {_VERIFIES} and need the token issuer")
    if not _HTTPS_URL.fullmatch(issuer) or (provider == "cognito" and not _COGNITO_ISSUER.fullmatch(issuer)):
        raise ConfigError("PORTAL_JWT_ISSUER is malformed: it must be the issuer exactly as it stands in the token")
    entra = _ENTRA_ISSUER.fullmatch(issuer) if provider == "entra" else None
    if provider == "entra" and entra is None:
        raise ConfigError(
            "PORTAL_JWT_ISSUER is malformed: for Microsoft Entra ID it must be "
            "https://login.microsoftonline.com/<tenant id>/v2.0 or https://sts.windows.net/<tenant id>/"
        )
    if not (env.get("PORTAL_JWT_AUDIENCE") or "").strip():
        raise ConfigError(f"PORTAL_JWT_AUDIENCE is not set: {_VERIFIES} and need the accepted audiences")
    audiences = _json(env, "PORTAL_JWT_AUDIENCE")
    if (
        not isinstance(audiences, list)
        or not 1 <= len(audiences) <= 20
        or not all(isinstance(a, str) and _AUDIENCE.fullmatch(a) for a in audiences)
    ):
        raise ConfigError("PORTAL_JWT_AUDIENCE must be a JSON list of app client ids or audiences")
    token_use = (env.get("PORTAL_JWT_TOKEN_USE") or "id").strip()
    if token_use not in ("id", "access"):
        raise ConfigError("PORTAL_JWT_TOKEN_USE must be id or access")
    jwks_url = _key_set_address(provider, issuer, (env.get("PORTAL_JWKS_URL") or "").strip(), entra)
    return TokenSettings(
        provider=provider, issuer=issuer, audiences=tuple(audiences), token_use=token_use, jwks_url=jwks_url
    )


def _key_set_address(provider: str, issuer: str, configured: str, entra: re.Match[str] | None) -> str:
    """Where the issuer's signing keys are read from. Never an address that is free to choose.

    A token signed with a key published at this address is believed. A wrong
    host here, by a slip or by design, would make whoever runs that host a
    signer of portal tokens. So the address follows from the issuer:

    - Amazon Cognito: always ``<issuer>/.well-known/jwks.json``.
      ``PORTAL_JWKS_URL`` is not used; naming any other address is an error.
    - Microsoft Entra ID: ``PORTAL_JWKS_URL`` must be set, and must be the key
      set of the issuer's own tenant on one of ``ENTRA_KEY_HOSTS``.
    """
    if provider == "cognito":
        derived = f"{issuer}/.well-known/jwks.json"  # where Amazon Cognito publishes a user pool's keys
        if configured and configured != derived:
            raise ConfigError(
                "PORTAL_JWKS_URL is not used with Amazon Cognito: the keys are read from the issuer's own "
                "address. Remove it"
            )
        return derived
    if not configured:
        raise ConfigError(f"PORTAL_JWKS_URL is not set: {_VERIFIES} and need the address of the issuer's keys")
    tenant = (entra.group("v2") or entra.group("v1")) if entra else ""
    if configured not in {f"https://{host}/{tenant}/discovery/v2.0/keys" for host in ENTRA_KEY_HOSTS}:
        raise ConfigError(
            "PORTAL_JWKS_URL is malformed: for Microsoft Entra ID it must be "
            "https://login.microsoftonline.com/<the issuer's tenant id>/discovery/v2.0/keys"
        )
    return configured


@dataclass(frozen=True)
class ActionSettings:
    """Configuration of one action function: one of the six parts ``ACTION_ROLES`` names.

    Deliberately smaller than ``Settings``: an action function does not need
    guardrail tags or the model allow-list. It needs the cells: the
    containment function to act in them, the registrar and the approver to
    know which tenant runs where, the release approver to know which
    pipeline a cell names and whose it is, and the two proposal functions
    to know which Workstreams there are and which of their accounts let a
    proposed change be checked.
    """

    env: str
    action_role: str
    registry_id: str
    registry_region: str
    identity_provider: str
    group_role_map: Mapping[str, str]
    group_tenant_map: Mapping[str, tuple[str, ...]]
    audit_table: str
    allowed_origins: tuple[str, ...] = ()
    cells: tuple[Cell, ...] = ()
    # Containment function only: the queue its background sweeps are sent to. None means the
    # feature is off and a contain does exactly what it did before sweeps existed.
    sweep_queue_url: str | None = None
    # Set instead of the address when ``PORTAL_SWEEP_QUEUE_URL`` holds something that is not a
    # queue address. That must not stop an emergency action: contain and release still work, and
    # every contain says that its background sweeps could not be scheduled, and why.
    sweep_queue_error: str | None = None
    # How the function verifies the caller's bearer token. None only in local development with
    # the header-based identity; inside AWS Lambda it is always set.
    token: TokenSettings | None = None


def _parse_tenant_map(raw: Any, role_map: Mapping[str, str]) -> dict[str, tuple[str, ...]]:
    if not isinstance(raw, dict):
        raise ConfigError("PORTAL_GROUP_TENANT_MAP must be a JSON object")
    result: dict[str, tuple[str, ...]] = {}
    for group, tenants in raw.items():
        if not isinstance(group, str) or not group or not isinstance(tenants, list):
            raise ConfigError("PORTAL_GROUP_TENANT_MAP maps a group to something that is not a list")
        for tenant in tenants:
            if tenant == ALL_TENANTS:
                # For platform it says what the role already holds. For readonly it gives a fleet
                # read and nothing else: no rule takes an authority from it (``authorities.tenants_of``
                # drops it, and ``holds_all_tenants`` looks at the role only).
                if role_map.get(group) not in ALL_TENANTS_ROLES:
                    raise ConfigError(
                        "PORTAL_GROUP_TENANT_MAP allows '*' only for a group mapped to platform or readonly"
                    )
            elif not isinstance(tenant, str) or not _TENANT.fullmatch(tenant):
                raise ConfigError("PORTAL_GROUP_TENANT_MAP holds a malformed tenant id")
        result[group] = tuple(dict.fromkeys(tenants))
    return result


def load_action_settings(env: Mapping[str, str] | None = None) -> ActionSettings:
    """Parse and validate the environment of an action function. Fails closed."""
    env = os.environ if env is None else env
    portal_env = _required(env, "PORTAL_ENV")
    if portal_env not in ("nonprod", "prod"):
        raise ConfigError("PORTAL_ENV must be nonprod or prod")
    action_role = _required(env, "PORTAL_ACTION_ROLE")
    if action_role not in ACTION_ROLES:
        raise ConfigError(f"PORTAL_ACTION_ROLE must be {ACTION_ROLES_SAID}")
    provider = _required(env, "PORTAL_IDENTITY_PROVIDER")
    if provider not in ("cognito", "entra"):
        raise ConfigError("PORTAL_IDENTITY_PROVIDER must be cognito or entra")
    role_map = _parse_role_map(_json(env, "PORTAL_GROUP_ROLE_MAP"))
    origins = _json(env, "PORTAL_ALLOWED_ORIGINS", required=False, default=[])
    if not isinstance(origins, list) or not all(isinstance(o, str) for o in origins) or "*" in origins:
        raise ConfigError("PORTAL_ALLOWED_ORIGINS must be a JSON list of explicit origins")
    return ActionSettings(
        env=portal_env,
        action_role=action_role,
        registry_id=_match(_SLUG, _required(env, "PORTAL_REGISTRY_ID"), "PORTAL_REGISTRY_ID"),
        registry_region=_match(_REGION, _required(env, "PORTAL_REGISTRY_REGION"), "PORTAL_REGISTRY_REGION"),
        identity_provider=provider,
        group_role_map=role_map,
        group_tenant_map=_parse_tenant_map(_json(env, "PORTAL_GROUP_TENANT_MAP"), role_map),
        audit_table=_match(_TABLE_NAME, _required(env, "PORTAL_AUDIT_TABLE"), "PORTAL_AUDIT_TABLE"),
        allowed_origins=tuple(origins),
        # The containment function acts in the cells. The registrar and approver functions only
        # read which tenant each cell belongs to, to refuse a registration that names another
        # tenant's Runtime, Tool Gateway or policy engine. The release approver reads which
        # pipeline a cell names, and the tenant of every cell that names it. The two proposal
        # functions read which Workstreams there are, and assume the reader of a cell that
        # says ``proposalChecks``.
        cells=_parse_cells(_json(env, "PORTAL_CELLS")),
        **_sweep_queue(env, action_role),
        token=_parse_token_settings(env, provider),
    )


def _sweep_queue(env: Mapping[str, str], action_role: str) -> dict[str, str | None]:
    """The containment function's sweep queue: its address, or why the configured value is not one.

    Unset or empty means the feature is off. A value that is not a queue
    address is the one malformed setting that is not a configuration error:
    the queue is an addition to containment, and a mistake in it must not
    take contain and release away.
    """
    value = (env.get("PORTAL_SWEEP_QUEUE_URL") or "").strip()
    if action_role != "containment" or not value:
        return {"sweep_queue_url": None, "sweep_queue_error": None}
    if not _QUEUE_URL.fullmatch(value):
        return {
            "sweep_queue_url": None,
            "sweep_queue_error": "the setting PORTAL_SWEEP_QUEUE_URL is not an Amazon SQS queue address",
        }
    return {"sweep_queue_url": value, "sweep_queue_error": None}


SWEEPER_ROLE = "sweeper"


@dataclass(frozen=True)
class SweeperSettings:
    """Configuration of the sweeper function. It serves no caller, so it has no identity settings."""

    env: str
    registry_region: str
    audit_table: str
    cells: tuple[Cell, ...]


def load_sweeper_settings(env: Mapping[str, str] | None = None) -> SweeperSettings:
    """Parse and validate the environment of the sweeper function. Fails closed."""
    env = os.environ if env is None else env
    if _required(env, "PORTAL_ACTION_ROLE") != SWEEPER_ROLE:
        raise ConfigError("PORTAL_ACTION_ROLE must be sweeper for the sweeper function")
    portal_env = _required(env, "PORTAL_ENV")
    if portal_env not in ("nonprod", "prod"):
        raise ConfigError("PORTAL_ENV must be nonprod or prod")
    return SweeperSettings(
        env=portal_env,
        registry_region=_match(_REGION, _required(env, "PORTAL_REGISTRY_REGION"), "PORTAL_REGISTRY_REGION"),
        audit_table=_match(_TABLE_NAME, _required(env, "PORTAL_AUDIT_TABLE"), "PORTAL_AUDIT_TABLE"),
        cells=_parse_cells(_json(env, "PORTAL_CELLS")),
    )


COST_COLLECTOR_ROLE = "cost-collector"
DEFAULT_COST_REFRESH_HOURS = 12
# What the collector accepts as its interval, in hours. The stack offers 6 to 24.
MIN_COST_REFRESH_HOURS, MAX_COST_REFRESH_HOURS = 1, 168


@dataclass(frozen=True)
class CostAccount:
    """One account whose cost the collector reads: its cost reader role, and the cells that run there."""

    account_id: str
    role_arn: str
    external_id: str | None
    alias: str | None
    cells: tuple[Cell, ...]

    @property
    def partition(self) -> str:
        """The AWS partition of the account, as the ARN of its cost reader role spells it."""
        return self.role_arn.split(":", 2)[1]


@dataclass(frozen=True)
class CollectorSettings:
    """Configuration of the cost collector function. It serves no caller, so it has no identity settings.

    It reads no registry and no Runtime. Of a cell it uses the account, the
    cost reader role, the external id, the alias, and the tenant and
    environment that name the cell's budget.
    """

    env: str
    home_region: str  # the portal's own Region: where the snapshot table is, and where roles are assumed from
    cost_table: str
    refresh_hours: int
    accounts: tuple[CostAccount, ...]
    # Optional: the role in the payer account that reads which cost allocation tags are active.
    billing_reader_role_arn: str | None = None
    billing_reader_external_id: str | None = None


def _cost_accounts(cells: tuple[Cell, ...]) -> tuple[CostAccount, ...]:
    """The accounts with a cost reader, in order of account id, each with its cells that name the role.

    The cost reader is one role of an account with one external id. Cells of
    one account that name two roles, or two external ids, are a
    configuration error: the collector would otherwise present whichever it
    met first.
    """
    by_account: dict[str, list[Cell]] = {}
    for cell in cells:
        if cell.cost_role_arn:
            by_account.setdefault(cell.account_id, []).append(cell)
    accounts = []
    for account_id in sorted(by_account):
        found = by_account[account_id]
        if len({(cell.cost_role_arn, cell.external_id) for cell in found}) != 1:
            raise ConfigError(
                "PORTAL_CELLS names more than one cost reader role or external id for one account: "
                "the cost reader of an account is one role with one external id"
            )
        accounts.append(
            CostAccount(
                account_id=account_id,
                role_arn=found[0].cost_role_arn or "",
                external_id=found[0].external_id,
                alias=next((cell.account_alias for cell in found if cell.account_alias), None),
                cells=tuple(found),
            )
        )
    return tuple(accounts)


def load_collector_settings(env: Mapping[str, str] | None = None) -> CollectorSettings:
    """Parse and validate the environment of the cost collector function. Fails closed."""
    env = os.environ if env is None else env
    if _required(env, "PORTAL_ACTION_ROLE") != COST_COLLECTOR_ROLE:
        raise ConfigError("PORTAL_ACTION_ROLE must be cost-collector for the cost collector function")
    portal_env = _required(env, "PORTAL_ENV")
    if portal_env not in ("nonprod", "prod"):
        raise ConfigError("PORTAL_ENV must be nonprod or prod")
    hours_raw = (env.get("PORTAL_COST_REFRESH_HOURS") or str(DEFAULT_COST_REFRESH_HOURS)).strip()
    try:
        hours = int(hours_raw)
    except ValueError as exc:
        raise ConfigError("PORTAL_COST_REFRESH_HOURS must be an integer") from exc
    if not MIN_COST_REFRESH_HOURS <= hours <= MAX_COST_REFRESH_HOURS:
        raise ConfigError(
            f"PORTAL_COST_REFRESH_HOURS must be between {MIN_COST_REFRESH_HOURS} and {MAX_COST_REFRESH_HOURS}"
        )
    role = _optional(
        _ROLE_ARN, (env.get("PORTAL_BILLING_READER_ROLE_ARN") or "").strip(), "PORTAL_BILLING_READER_ROLE_ARN"
    )
    external_id = _optional(
        _EXTERNAL_ID,
        (env.get("PORTAL_BILLING_READER_EXTERNAL_ID") or "").strip(),
        "PORTAL_BILLING_READER_EXTERNAL_ID",
    )
    if external_id and not role:
        raise ConfigError("PORTAL_BILLING_READER_EXTERNAL_ID is set but PORTAL_BILLING_READER_ROLE_ARN is not")
    if role and not external_id:
        raise ConfigError("PORTAL_BILLING_READER_ROLE_ARN is set but PORTAL_BILLING_READER_EXTERNAL_ID is not")
    return CollectorSettings(
        env=portal_env,
        home_region=_match(_REGION, _required(env, "PORTAL_REGISTRY_REGION"), "PORTAL_REGISTRY_REGION"),
        cost_table=_match(_TABLE_NAME, _required(env, "PORTAL_COST_TABLE"), "PORTAL_COST_TABLE"),
        refresh_hours=hours,
        accounts=_cost_accounts(_parse_cells(_json(env, "PORTAL_CELLS"))),
        billing_reader_role_arn=role,
        billing_reader_external_id=external_id,
    )


_cached_action: tuple[tuple[str | None, ...], ActionSettings] | None = None


def get_action_settings() -> ActionSettings:
    global _cached_action
    snapshot = tuple(os.environ.get(key) for key in _CONFIG_KEYS)
    if _cached_action is not None and _cached_action[0] == snapshot:
        return _cached_action[1]
    try:
        settings = load_action_settings()
    except ConfigError as exc:
        logger.error("Action configuration rejected: %s", exc)
        raise
    _cached_action = (snapshot, settings)
    return settings


# An AWS Secrets Manager secret ARN (the complete one, with the service's six-character suffix or without).
_SECRET_ARN = re.compile(
    r"arn:aws[a-z-]{0,10}:secretsmanager:(?P<region>[a-z]{2}(-[a-z]+)+-[0-9]):[0-9]{12}:secret:[A-Za-z0-9/_+=.@-]{1,512}",
    re.ASCII,
)
# An HTTP API route key: a method and a path.
_ROUTE_KEY = re.compile(r"(GET|HEAD) /[A-Za-z0-9/_.-]{0,200}", re.ASCII)
DEFAULT_HEALTH_ROUTE_KEY = "GET /api/v1/health"
# The route that hands a person the caller key, and so cannot ask for one: the profile read.
DEFAULT_SESSION_ROUTE_KEY = "GET /api/v1/users/me"
MAX_ORIGIN_SECRETS = 4


@dataclass(frozen=True)
class AuthorizerSettings:
    """What the gateway authorizer needs (``portal_api/identity/gateway_authorizer.py``).

    It decides nothing about roles, so it has no group map, and it reads no
    registry and no cell.
    """

    identity_provider: str  # cognito | entra
    token: TokenSettings  # the same token settings as the functions behind it
    # Every generation of the origin secret that is accepted, in the order the stack hands them
    # over: the generation after the one the distribution sends, the one after that, the one the
    # distribution sends, the one before. The order decides one thing: a caller key is made with
    # the first of them that is read.
    origin_secret_arns: tuple[str, ...]
    origin_secret_region: str  # the Region of those secrets, from their ARNs
    health_route_key: str  # the one route that needs the origin secret and no token
    # The one route that needs the origin secret and the token, and no caller key: it hands the key out.
    session_route_key: str = DEFAULT_SESSION_ROUTE_KEY


def load_authorizer_settings(env: Mapping[str, str] | None = None) -> AuthorizerSettings:
    """Settings of the gateway authorizer. A missing or malformed value raises ``ConfigError``."""
    env = os.environ if env is None else env
    provider = _required(env, "PORTAL_IDENTITY_PROVIDER")
    if provider not in ("cognito", "entra"):
        raise ConfigError("PORTAL_IDENTITY_PROVIDER must be cognito or entra")
    token = _parse_token_settings(env, provider)
    if token is None:
        raise ConfigError("PORTAL_JWT_ISSUER is not set: the gateway authorizer verifies the caller's token")
    arns = _json(env, "PORTAL_ORIGIN_SECRET_ARNS")
    if (
        not isinstance(arns, list)
        or not 1 <= len(arns) <= MAX_ORIGIN_SECRETS
        or not all(isinstance(arn, str) and _SECRET_ARN.fullmatch(arn) for arn in arns)
        or len(set(arns)) != len(arns)
    ):
        raise ConfigError(
            f"PORTAL_ORIGIN_SECRET_ARNS must be a JSON list of one to {MAX_ORIGIN_SECRETS} different "
            "AWS Secrets Manager secret ARNs"
        )
    regions = {_SECRET_ARN.fullmatch(arn).group("region") for arn in arns}  # type: ignore[union-attr]
    if len(regions) != 1:
        raise ConfigError("PORTAL_ORIGIN_SECRET_ARNS must name secrets of one Region")
    health = (env.get("PORTAL_HEALTH_ROUTE_KEY") or DEFAULT_HEALTH_ROUTE_KEY).strip()
    if not _ROUTE_KEY.fullmatch(health):
        raise ConfigError("PORTAL_HEALTH_ROUTE_KEY must be a route key such as 'GET /api/v1/health'")
    session = (env.get("PORTAL_SESSION_ROUTE_KEY") or DEFAULT_SESSION_ROUTE_KEY).strip()
    if not _ROUTE_KEY.fullmatch(session):
        raise ConfigError("PORTAL_SESSION_ROUTE_KEY must be a route key such as 'GET /api/v1/users/me'")
    if session == health:
        # One route key cannot be asked two different things: the health route needs no token.
        raise ConfigError("PORTAL_SESSION_ROUTE_KEY and PORTAL_HEALTH_ROUTE_KEY must name different routes")
    return AuthorizerSettings(
        identity_provider=provider,
        token=token,
        # In the order given, which nothing here sorts: a caller key is made with the first one read.
        origin_secret_arns=tuple(arns),
        origin_secret_region=regions.pop(),
        health_route_key=health,
        session_route_key=session,
    )


def dev_auth_enabled(env: Mapping[str, str] | None = None) -> bool:
    """Local-development identity is allowed only outside AWS Lambda and only when asked for."""
    env = os.environ if env is None else env
    if env.get("AWS_LAMBDA_FUNCTION_NAME"):
        return False
    return env.get("PORTAL_DEV_AUTH") == "1"
