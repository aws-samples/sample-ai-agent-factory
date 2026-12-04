"""Pydantic models for AgentCore component configurations."""

import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .enums import (
    A2ACommunicationPattern,
    AgentFramework,
    AgentServerProtocol,
    DeploymentType,
    EvaluatorType,
    ExtractionStrategy,
    GatewayTargetType,
    MultiAgentPattern,
    OAuth2Provider,
    PolicyEffect,
    PythonRuntime,
    StrandsModelProvider,
)

# ============================================================================
# Runtime Configuration Models
# ============================================================================


class ModelConfiguration(BaseModel):
    """Model configuration for AI agents."""

    provider: StrandsModelProvider = StrandsModelProvider.BEDROCK
    model_id: str = Field(min_length=1, max_length=200)
    temperature: float = Field(ge=0.0, le=2.0, default=0.7)
    top_p: float = Field(ge=0.0, le=1.0, default=0.9)


class VPCConfiguration(BaseModel):
    """VPC configuration for AgentCore resources."""

    subnet_ids: list[str] = Field(min_length=1)
    security_group_ids: list[str] = Field(min_length=1)


class RuntimeConfiguration(BaseModel):
    """Configuration for AgentCore Runtime component.

    Aligns with agentcore CLI configure command options.
    """

    component_type: Literal["runtime"] = "runtime"
    name: str = Field(min_length=1, max_length=100)
    entrypoint: str = Field(min_length=1, max_length=255, default="agent.py")
    framework: AgentFramework = AgentFramework.STRANDS_AGENTS
    model: ModelConfiguration
    system_prompt: str = Field(max_length=100000)
    deployment_type: DeploymentType = DeploymentType.DIRECT_CODE_DEPLOY
    python_runtime: PythonRuntime = PythonRuntime.PYTHON_3_13
    protocol: AgentServerProtocol = AgentServerProtocol.HTTP

    # Model provider (Strands)
    model_provider: StrandsModelProvider = StrandsModelProvider.BEDROCK
    provider_api_key_ref: str | None = None  # Secrets Manager ARN for non-Bedrock

    # Multi-agent pattern
    multi_agent_pattern: MultiAgentPattern = MultiAgentPattern.NONE
    multi_agent_config: dict | None = None

    # Timeouts
    idle_timeout: int = Field(ge=60, le=28800, default=900)
    max_lifetime: int = Field(ge=60, le=28800, default=28800)

    # VPC (optional)
    vpc_config: VPCConfiguration | None = None

    # Observability
    enable_otel: bool = False

    # IAM (optional - auto-created if not provided)
    execution_role_arn: str | None = None


# ============================================================================
# Gateway Configuration Models
# ============================================================================


class OpenAPITargetConfig(BaseModel):
    """OpenAPI target configuration."""

    type: Literal["openapi"] = "openapi"
    spec_url: str | None = None
    spec_content: str | None = None

    @model_validator(mode="after")
    def validate_spec_source(self) -> "OpenAPITargetConfig":
        """Ensure at least one spec source is provided."""
        if not self.spec_url and not self.spec_content:
            raise ValueError("Either spec_url or spec_content must be provided")
        return self


class LambdaTargetConfig(BaseModel):
    """Lambda target configuration."""

    type: Literal["lambda"] = "lambda"
    function_arn: str | None = None  # Optional - auto-created if not provided

    @field_validator("function_arn")
    @classmethod
    def validate_lambda_arn(cls, v: str | None) -> str | None:
        """Validate Lambda ARN format if provided."""
        if v is None:
            return v
        pattern = r"^arn:aws:lambda:[a-z]{2}-[a-z]+-\d:\d{12}:function:[a-zA-Z0-9_-]+$"
        if not re.match(pattern, v):
            raise ValueError("Invalid Lambda ARN format. Expected: arn:aws:lambda:<region>:<account>:function:<name>")
        return v


class SmithyTargetConfig(BaseModel):
    """Smithy model target configuration."""

    type: Literal["smithy"] = "smithy"
    model_name: str = Field(default="dynamodb")


class MCPServerTargetConfig(BaseModel):
    """MCP Server target configuration."""

    type: Literal["mcp_server"] = "mcp_server"
    server_url: str = Field(min_length=1)


GatewayTargetConfig = Annotated[
    OpenAPITargetConfig | LambdaTargetConfig | SmithyTargetConfig | MCPServerTargetConfig,
    Field(discriminator="type"),
]


class APIKeyCredentials(BaseModel):
    """API key credentials for gateway targets."""

    # Write-only: validated on input, never serialised (``exclude=True``) and never read back by
    # any backend path -- the deploy path takes the key from the request, not from storage. Optional
    # so a record stored without it (every record, after this) still re-validates. See
    # services/credential_scrub.py for the dict-shaped boundaries.
    api_key: str | None = Field(default=None, min_length=1, exclude=True, repr=False)
    credential_location: Literal["header", "query"] = "header"
    credential_parameter_name: str = Field(default="X-API-Key")


class OAuth2Credentials(BaseModel):
    """OAuth2 credentials for gateway targets."""

    client_id: str = Field(min_length=1)
    # Drafts remain readable after historical plaintext references are scrubbed.
    # Deployment requires a valid, owner-bound Secrets Manager reference.
    client_secret_ref: str | None = Field(default=None, min_length=1)
    discovery_url: str = Field(min_length=1)
    scopes: list[str] = Field(default_factory=list)


class GatewayConfiguration(BaseModel):
    """Configuration for a Gateway component (AgentCore or a customer's LiteLLM).

    Aligns with agentcore gateway CLI commands.

    ``gateway_provider`` selects WHICH MCP gateway implementation deploys this
    node. ``agentcore`` (the default, so every stored canvas keeps working with
    no migration) creates a real AgentCore Gateway from ``target_type`` /
    ``target_config``. ``litellm`` instead points the agent at a LiteLLM MCP
    Gateway the customer already runs — nothing is created in AWS beyond a
    Secrets Manager entry for the virtual key, so the target fields are unused
    and NOT required. See ``services/litellm_gateway_deployer.py``.
    """

    model_config = ConfigDict(populate_by_name=True)

    component_type: Literal["gateway"] = "gateway"
    name: str = Field(min_length=1, max_length=100)
    gateway_provider: Literal["agentcore", "litellm"] = Field(alias="gatewayProvider", default="agentcore")
    # Required for the agentcore provider, enforced in validate_target_config_type.
    # Optional at the field level because a LiteLLM gateway has no AgentCore target.
    target_type: GatewayTargetType | None = None
    target_config: GatewayTargetConfig | None = None
    enable_semantic_search: bool = True

    # ---- LiteLLM MCP Gateway (gateway_provider == "litellm") ----
    # Base URL of the customer's LiteLLM proxy. Validated against the SSRF
    # denylist (https-only, no private/IMDS addresses) by the deployer, not here,
    # so that guard stays in one place.
    litellm_base_url: str | None = Field(alias="litellmBaseUrl", default=None, max_length=2048)
    # Write-only raw virtual key — minted into Secrets Manager then dropped, same
    # hygiene contract as ConnectorConfig.secret_value. exclude=True keeps it out
    # of every model_dump() (canvas JSON, deployment record, logs); repr=False
    # keeps it out of __repr__ and exception output.
    litellm_api_key: str | None = Field(alias="litellmApiKey", default=None, exclude=True, repr=False)
    # The Secrets Manager ARN that replaces the raw key. This is what persists.
    litellm_api_key_ref: str | None = Field(alias="litellmApiKeyRef", default=None)
    # Optional: pin specific LiteLLM MCP server aliases instead of the aggregate
    # endpoint. Empty means "all servers the key can see".
    litellm_servers: list[str] = Field(alias="litellmServers", default_factory=list)

    @field_validator("name")
    @classmethod
    def _normalize_gateway_name(cls, v: str) -> str:
        """Shift-left the AgentCore Gateway name regex (hyphen style) to the
        API boundary. NORMALIZE a fixable name (e.g. "My Gateway") rather than
        block the deploy; reject only names that sanitize to empty."""
        from ..services.naming import is_valid_agentcore_name, sanitize_agentcore_name

        if v is None or not str(v).strip():
            raise ValueError("gateway name must not be empty")
        if is_valid_agentcore_name(v, style="hyphen"):
            return v
        normalized = sanitize_agentcore_name(v, style="hyphen")
        if not normalized:
            raise ValueError(f"gateway name '{v}' cannot be normalized to a valid AgentCore name")
        return normalized

    # Credentials (optional, for OpenAPI targets)
    api_key_credentials: APIKeyCredentials | None = None
    oauth2_credentials: OAuth2Credentials | None = None

    # IAM (optional - auto-created if not provided)
    role_arn: str | None = None

    @model_validator(mode="after")
    def validate_target_config_type(self) -> "GatewayConfiguration":
        """Ensure target_config type matches target_type. Reject target types
        whose plumbing isn't implemented yet so callers get a clean 422
        instead of a silently-fallback deploy. See tasks/lessons.md Bug 106.

        Also owns the per-provider required-field split: an AgentCore gateway
        still MUST carry target_type + target_config (they became Optional only
        so the LiteLLM provider can omit them), and a LiteLLM gateway MUST carry
        a base URL. Both are 422s at the API boundary either way.
        """
        if self.gateway_provider == "litellm":
            if not (self.litellm_base_url or "").strip():
                raise ValueError("litellm_base_url is required when gateway_provider is 'litellm'")
            # A LiteLLM gateway has no AgentCore target; ignore any that rode
            # along rather than failing a canvas the user simply switched over.
            return self

        if self.target_type is None or self.target_config is None:
            raise ValueError("target_type and target_config are required when gateway_provider is 'agentcore'")

        type_mapping = {
            GatewayTargetType.OPENAPI: "openapi",
            GatewayTargetType.LAMBDA: "lambda",
            GatewayTargetType.SMITHY: "smithy",
        }
        # Unsupported types — reject loudly at the API boundary.
        unsupported = {
            GatewayTargetType.API_GATEWAY: (
                "api_gateway target type is not yet implemented. "
                "Use 'lambda' or 'openapi' for now, or wire your API GW REST stage "
                "through an OpenAPI export."
            ),
            GatewayTargetType.PREBUILT: (
                "prebuilt target type is not yet implemented. "
                "Wire the underlying OpenAPI/Lambda manually until this lands."
            ),
        }
        if self.target_type in unsupported:
            raise ValueError(unsupported[self.target_type])
        expected_type = type_mapping.get(self.target_type)
        if expected_type and self.target_config.type != expected_type:
            raise ValueError(
                f"target_config type '{self.target_config.type}' does not match target_type '{self.target_type.value}'"
            )
        return self


# ============================================================================
# SaaS Connector Configuration Model
# ============================================================================


class ConnectorConfig(BaseModel):
    """A single SaaS connector to deploy as a Gateway OpenAPI target.

    Mirrors the per-connector dict that ``gateway_deployer.deploy_gateway`` expects
    (snake_case canonical fields). ``connector_id`` is validated against the curated
    catalog (``services.connectors.known_connector_ids``) and ``auth_method`` against
    that connector's advertised methods (``services.connectors.supports_auth``) — both
    loud-reject at the API boundary so a typo is a 422 instead of a mid-SFN crash
    (mirrors the GatewayConfiguration / RuntimeConfig validation style).

    HARD RULE — secret hygiene: ``secret_value`` is WRITE-ONLY. It is a transient
    raw credential used once to mint a Secrets Manager secret in the gateway step;
    it is excluded from serialization (``Field(exclude=True)``) so it never lands in
    the canvas JSON, the deployment record, or logs. Only ``secret_arn`` is persisted.
    """

    model_config = ConfigDict(populate_by_name=True)

    connector_id: str = Field(alias="connectorId", min_length=1)
    auth_method: Literal["api_key", "oauth2_cc"] = Field(alias="authMethod")

    # Write-only raw credential — minted into a Secrets Manager secret then dropped.
    # exclude=True keeps it out of every model_dump()/serialized payload (DDB, canvas,
    # logs); repr=False keeps it out of __repr__/exception output.
    secret_value: str | None = Field(alias="secretValue", default=None, exclude=True, repr=False)
    secret_arn: str | None = Field(alias="secretArn", default=None)

    # OpenAPI spec source (one of; catalog default used if neither).
    spec_url: str | None = Field(alias="specUrl", default=None)
    spec_inline: str | None = Field(alias="specInline", default=None)

    # oauth2_cc only.
    scopes: list[str] = Field(default_factory=list)
    client_id: str | None = Field(alias="clientId", default=None)
    oauth_vendor: str | None = Field(alias="oauthVendor", default=None)
    discovery_url: str | None = Field(alias="discoveryUrl", default=None)

    # Phase 3 (Loom) OBO identity propagation. "m2m" (default) = shared
    # machine-to-machine client-credentials; "obo" = on-behalf-of token exchange
    # so the agent calls the connector AS THE END-USER (RFC 8693 / RFC 7523).
    # OBO requires the CustomOauth2 vendor + a token-exchange-capable IdP.
    delegation_mode: Literal["m2m", "obo"] = Field(alias="delegationMode", default="m2m")
    obo_grant_type: Literal["TOKEN_EXCHANGE", "JWT_AUTHORIZATION_GRANT"] | None = Field(
        alias="oboGrantType", default=None
    )
    # Phase 1 (Loom-study 1.2): explicit RFC 8693 `audience` for the OBO exchange.
    # Okta custom authorization servers REJECT a token exchange without an
    # explicit audience — a hard blocker for a common enterprise IdP. Threaded
    # into the exchange call; falls back to the subject token's aud when unset.
    oauth_audience: str | None = Field(alias="oauthAudience", default=None, max_length=512)

    # api_key only (catalog provides defaults).
    credential_location: str | None = Field(alias="credentialLocation", default=None)
    credential_parameter_name: str | None = Field(alias="credentialParameterName", default=None)
    credential_prefix: str | None = Field(alias="credentialPrefix", default=None)

    @field_validator("credential_location", mode="before")
    @classmethod
    def _normalize_credential_location(cls, v):
        """Normalize + constrain to the Gateway API enum (HEADER|QUERY_PARAMETER).

        A bad literal becomes a clean 422 here instead of a mid-deploy boto3
        ValidationException. Case-insensitive so 'header' from the UI still passes.
        """
        if v is None or v == "":
            return None
        norm = str(v).strip().upper()
        if norm not in ("HEADER", "QUERY_PARAMETER"):
            raise ValueError(f"credential_location must be 'HEADER' or 'QUERY_PARAMETER' (got '{v}').")
        return norm

    @model_validator(mode="after")
    def _validate_connector(self) -> "ConnectorConfig":
        """Loud-reject unknown connector ids / unsupported auth methods."""
        # Lazy import: the connectors catalog lives under app.services, and
        # importing that package at module load would create a cycle
        # (services -> validation -> app.models). The module itself is pure data.
        from ..services import connectors as connectors_catalog

        if self.connector_id not in connectors_catalog.known_connector_ids():
            raise ValueError(
                f"connector_id '{self.connector_id}' is not a known connector. "
                f"Valid ids: {connectors_catalog.known_connector_ids()}."
            )
        if not connectors_catalog.supports_auth(self.connector_id, self.auth_method):
            raise ValueError(f"connector '{self.connector_id}' does not support auth_method '{self.auth_method}'.")
        return self


# ============================================================================
# Memory Configuration Models
# ============================================================================


class MemoryConfiguration(BaseModel):
    """Configuration for AgentCore Memory component."""

    component_type: Literal["memory"] = "memory"
    name: str = Field(min_length=1, max_length=100)
    enabled: bool = True
    # Memory is typically configured at runtime level

    @field_validator("name")
    @classmethod
    def _normalize_memory_name(cls, v: str) -> str:
        """Shift-left the AgentCore Memory name regex (underscore style) to the
        API boundary (Bug 155). NORMALIZE a fixable name (e.g. "My Memory")
        rather than block the deploy; reject only names that sanitize to empty."""
        from ..services.naming import is_valid_agentcore_name, sanitize_agentcore_name

        if v is None or not str(v).strip():
            raise ValueError("memory name must not be empty")
        if is_valid_agentcore_name(v, style="underscore"):
            return v
        normalized = sanitize_agentcore_name(v, style="underscore", prefix="mem")
        if not normalized:
            raise ValueError(f"memory name '{v}' cannot be normalized to a valid AgentCore name")
        return normalized


# ============================================================================
# Code Interpreter Configuration Models
# ============================================================================


class CodeInterpreterConfiguration(BaseModel):
    """Configuration for AgentCore Code Interpreter component."""

    component_type: Literal["code_interpreter"] = "code_interpreter"
    name: str = Field(min_length=1, max_length=100)
    enabled: bool = True
    # Code interpreter is a built-in tool


# ============================================================================
# Browser Configuration Models
# ============================================================================


class BrowserConfiguration(BaseModel):
    """Configuration for AgentCore Browser component."""

    component_type: Literal["browser"] = "browser"
    name: str = Field(min_length=1, max_length=100)
    enabled: bool = True
    # Browser is a built-in tool


# ============================================================================
# Guardrails Configuration Models
# ============================================================================


class GuardrailsConfiguration(BaseModel):
    """Configuration for Amazon Bedrock Guardrails component."""

    component_type: Literal["guardrails"] = "guardrails"
    name: str = Field(min_length=1, max_length=100)
    enabled: bool = True
    mode: str = "existing"  # "existing" or "create_new"
    guardrail_id: str | None = None
    guardrail_version: str | None = None
    # Create-new mode fields
    content_filters: dict | None = None  # {hate: "MEDIUM", violence: "HIGH", ...}
    pii_filters: list | None = None  # [{type: "EMAIL", action: "ANONYMIZE"}, ...]
    denied_topics: list | None = None  # [{name: str, definition: str}, ...]
    word_filters: list | None = None  # ["word1", "word2"]


# ============================================================================
# Observability Configuration Models
# ============================================================================


class ObservabilityConfiguration(BaseModel):
    """Configuration for AgentCore Observability component.

    Supports the AgentCore-native CloudWatch sidecar, Langfuse, and any
    OTLP-compatible backend via the ``custom`` provider.
    """

    component_type: Literal["observability"] = "observability"
    name: str = Field(min_length=1, max_length=100)
    enable_otel: bool = False

    # OTLP backend selection
    provider: Literal[
        "langfuse",
        "custom",
    ] = "langfuse"
    otlp_endpoint: str | None = Field(default=None, max_length=2048)
    otlp_protocol: Literal["http/protobuf", "grpc"] = "http/protobuf"
    service_name: str | None = Field(default=None, max_length=200)
    sample_rate: float = Field(ge=0.0, le=1.0, default=1.0)
    resource_attributes: dict[str, str] = Field(default_factory=dict)

    # Auth: Secrets Manager ARN holding the OTEL_EXPORTER_OTLP_HEADERS string
    auth_header_secret_arn: str | None = Field(default=None, max_length=2048)
    extra_headers: dict[str, str] = Field(default_factory=dict)


# ============================================================================
# Identity Configuration Models
# ============================================================================


class CustomOAuth2Config(BaseModel):
    """Custom OAuth2 provider configuration."""

    authorization_url: str = Field(min_length=1)
    token_url: str = Field(min_length=1)
    user_info_url: str | None = None


class OAuth2Configuration(BaseModel):
    """OAuth2 credential configuration."""

    provider: OAuth2Provider
    client_id: str = Field(min_length=1)
    # A scrubbed historical canvas must remain available for owner repair.
    client_secret_ref: str | None = Field(default=None, min_length=1)
    scopes: list[str] = Field(default_factory=list)
    custom_config: CustomOAuth2Config | None = None

    @model_validator(mode="after")
    def validate_custom_config(self) -> "OAuth2Configuration":
        """Ensure custom_config is provided when provider is 'custom'."""
        if self.provider == OAuth2Provider.CUSTOM and self.custom_config is None:
            raise ValueError("custom_config is required when provider is 'custom'")
        return self


class APIKeyConfiguration(BaseModel):
    """API key credential configuration."""

    key_name: str = Field(min_length=1, max_length=100)
    key_value_ref: str = Field(min_length=1)  # Reference to Secrets Manager
    header_name: str = Field(min_length=1, max_length=100)


class IdentityConfiguration(BaseModel):
    """Configuration for AgentCore Identity component."""

    component_type: Literal["identity"] = "identity"
    name: str = Field(min_length=1, max_length=100)
    credential_type: Literal["oauth2", "api_key"]
    oauth2_config: OAuth2Configuration | None = None
    api_key_config: APIKeyConfiguration | None = None

    @model_validator(mode="after")
    def validate_credential_config(self) -> "IdentityConfiguration":
        """Ensure appropriate config is provided based on credential_type."""
        if self.credential_type == "oauth2" and self.oauth2_config is None:
            raise ValueError("oauth2_config is required when credential_type is 'oauth2'")
        if self.credential_type == "api_key" and self.api_key_config is None:
            raise ValueError("api_key_config is required when credential_type is 'api_key'")
        return self


# ============================================================================
# Evaluation Configuration Models
# ============================================================================


class CustomEvaluatorConfig(BaseModel):
    """Custom evaluator configuration."""

    evaluator_name: str = Field(min_length=1, max_length=100)
    evaluator_code: str = Field(min_length=1)  # Python code for custom evaluator
    description: str | None = None


class EvaluatorConfig(BaseModel):
    """Individual evaluator configuration."""

    evaluator_type: EvaluatorType
    enabled: bool = True
    threshold: float = Field(ge=0.0, le=1.0, default=0.7)
    custom_config: CustomEvaluatorConfig | None = None

    @model_validator(mode="after")
    def validate_custom_evaluator(self) -> "EvaluatorConfig":
        """Ensure custom_config is provided when type is CUSTOM."""
        if self.evaluator_type == EvaluatorType.CUSTOM and self.custom_config is None:
            raise ValueError("custom_config is required when evaluator_type is 'custom'")
        return self


class EvaluationConfiguration(BaseModel):
    """Configuration for AgentCore Evaluation component.

    Supports both on-demand evaluation during development and
    continuous monitoring in production with automatic sampling.
    """

    component_type: Literal["evaluation"] = "evaluation"
    name: str = Field(min_length=1, max_length=100)
    enabled: bool = True

    # Evaluators to use
    evaluators: list[EvaluatorConfig] = Field(default_factory=list)

    # Evaluation mode
    mode: Literal["on_demand", "continuous"] = "on_demand"

    # Sampling rate for continuous mode (0.0 to 1.0)
    sampling_rate: float = Field(ge=0.0, le=1.0, default=0.1)

    # CloudWatch dashboard integration
    enable_dashboard: bool = True

    # Extraction strategy for evaluation data
    extraction_strategy: ExtractionStrategy = ExtractionStrategy.SEMANTIC


# ============================================================================
# Policy Configuration Models (Cedar-based)
# ============================================================================


class PolicyCondition(BaseModel):
    """Cedar policy condition."""

    attribute: str = Field(min_length=1)
    operator: Literal["==", "!=", "<", ">", "<=", ">=", "in", "contains"] = "=="
    value: str = Field(min_length=1)


class PolicyRule(BaseModel):
    """Individual Cedar policy rule."""

    rule_id: str = Field(min_length=1, max_length=100)
    effect: PolicyEffect
    principal: str | None = None  # e.g., "User::\"admin\"" or "*"
    action: str | None = None  # e.g., "Action::\"invoke_tool\""
    resource: str | None = None  # e.g., "Tool::\"database_query\""
    conditions: list[PolicyCondition] = Field(default_factory=list)
    description: str | None = None


class PolicyConfiguration(BaseModel):
    """Configuration for AgentCore Policy component.

    Uses Cedar language for fine-grained access control policies.
    Evaluates requests in real-time to determine whether tool
    invocations should be allowed or denied.
    """

    component_type: Literal["policy"] = "policy"
    name: str = Field(min_length=1, max_length=100)
    enabled: bool = True

    # Policy rules
    rules: list[PolicyRule] = Field(default_factory=list)

    # Default behavior when no rules match
    default_effect: PolicyEffect = PolicyEffect.FORBID

    # Enable natural language policy authoring
    enable_nl_authoring: bool = False

    # Policy validation strictness
    strict_validation: bool = True

    # Audit logging for policy decisions
    enable_audit_log: bool = True


# ============================================================================
# Advanced Memory Configuration (Extended)
# ============================================================================


class AdvancedMemoryConfiguration(BaseModel):
    """Extended Memory configuration with extraction strategies.

    Supports dual-layer architecture (short-term + long-term),
    multiple extraction strategies, and vector-based semantic search.
    """

    component_type: Literal["advanced_memory"] = "advanced_memory"
    name: str = Field(min_length=1, max_length=100)
    enabled: bool = True

    # Extraction strategies
    extraction_strategies: list[ExtractionStrategy] = Field(default_factory=lambda: [ExtractionStrategy.SEMANTIC])

    # Short-term memory settings
    short_term_enabled: bool = True
    short_term_max_messages: int = Field(ge=1, le=1000, default=100)

    # Long-term memory settings
    long_term_enabled: bool = True
    vector_store_type: str | None = None  # e.g., "pinecone", "opensearch"

    # Session management
    session_timeout_minutes: int = Field(ge=1, le=10080, default=60)  # max 7 days
    enable_branching: bool = False  # Allow conversation branching


# ============================================================================
# A2A (Agent-to-Agent) Configuration Models
# ============================================================================


class AgentEndpoint(BaseModel):
    """Configuration for a remote agent endpoint."""

    agent_id: str = Field(min_length=1, max_length=100)
    endpoint_url: str = Field(min_length=1)
    protocol: Literal["HTTP", "MCP", "A2A"] = "A2A"
    description: str | None = None


class A2AConfiguration(BaseModel):
    """Configuration for Agent-to-Agent communication component.

    Enables multi-agent orchestration with various communication patterns
    including hierarchical, peer-to-peer, broadcast, and handoff patterns.
    """

    component_type: Literal["a2a"] = "a2a"
    name: str = Field(min_length=1, max_length=100)
    enabled: bool = True

    # Communication pattern
    pattern: A2ACommunicationPattern = A2ACommunicationPattern.PEER_TO_PEER

    # Connected agents (for multi-agent workflows)
    agent_endpoints: list[AgentEndpoint] = Field(default_factory=list)

    # Orchestration settings
    timeout_seconds: int = Field(ge=1, le=300, default=60)
    max_retries: int = Field(ge=0, le=10, default=3)
    enable_parallel_execution: bool = False

    # Message routing
    enable_message_routing: bool = True
    routing_strategy: Literal["round_robin", "capability_based", "load_balanced"] = "capability_based"

    # Context sharing between agents
    share_context: bool = True
    context_window_size: int = Field(ge=1, le=100, default=10)


class ToolConfiguration(BaseModel):
    """Configuration for tool nodes (managed search, weather, custom tools, etc.)."""

    component_type: Literal["tool"] = "tool"
    name: str = Field(min_length=1, max_length=200)
    tool_id: str = Field(default="")
    description: str = Field(default="", max_length=2000)
    enabled: bool = True
    is_custom: bool = False
    lambda_code: str | None = None
    input_schema: dict | None = None
    display_name: str | None = None
    is_knowledge_base: bool | None = None


# ============================================================================
# Union Type for All Component Configurations
# ============================================================================

ComponentConfiguration = Annotated[
    RuntimeConfiguration
    | GatewayConfiguration
    | MemoryConfiguration
    | CodeInterpreterConfiguration
    | BrowserConfiguration
    | ObservabilityConfiguration
    | IdentityConfiguration
    | EvaluationConfiguration
    | PolicyConfiguration
    | AdvancedMemoryConfiguration
    | A2AConfiguration
    | GuardrailsConfiguration
    | ToolConfiguration,
    Field(discriminator="component_type"),
]
