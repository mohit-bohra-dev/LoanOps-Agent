"""Single source of truth for all configuration.

All application code reads config via get_settings() (or Settings() for
one-off / test construction). No direct os.environ calls outside this module.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Any, Literal, Self

from pydantic import BaseModel, Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class LoanApiConfig(BaseModel):
    base_url: str = ""
    api_key: str = ""  # Bearer token for upstream Loan Services API
    timeout_seconds: int = 30
    api_version: str = "1.0"
    summary_pdm_model: bool = False
    # Path templates — Loan Services swagger uses PascalCase /api/Loans/...
    get_loan_path: str = "/api/Loans/{loan_id}"
    get_loan_summary_path: str = "/api/Loans/{loan_id}/Summary"
    get_borrower_summary_path: str = "/api/Loans/{loan_id}/BorrowerSummary"
    get_payment_schedules_path: str = "/api/Loans/{loan_id}/PaymentSchedules"
    get_escrows_path: str = "/api/Loans/{loan_id}/Escrows"
    get_delinquencies_path: str = "/api/Loans/{loan_id}/Delinquencies"
    search_path: str = "/api/loans/search"  # unused — real API has no name search
    search_query_param: str = "borrowerName"  # unused — real API has no name search


class ConfluenceConfig(BaseModel):
    base_url: str = ""
    api_token: str = ""
    username: str = ""
    space_keys: list[str] = []
    # Curated ingest allowlist (SC space Escrow + Hardship seeds)
    page_ids: list[str] = Field(default_factory=list)
    ancestor_ids: list[str] = Field(default_factory=list)
    expand_children: bool = True
    pii_scrub: Literal["regex", "presidio", "off"] = "regex"
    # Offline SOP bodies (file mode). Product live Confluence skips this as truth.
    artifact_dir: str = "data/pipeline_store/Postgres/sop_page_cache"


class DataConfig(BaseModel):
    """Loan + SOP source selection.

    Prefer independent switches:
      DATA__LOAN_SOURCE=mock|real
      DATA__SOP_SOURCE=local|confluence|both
      DATA__SOP_CONFLUENCE_MODE=cache|live

    Deprecated: DATA__MODE=mock|real (maps loan_source; real → sop both+live).
    """

    # Deprecated unified switch — prefer loan_source + sop_source.
    mode: Literal["mock", "real"] | None = None
    loan_source: Literal["mock", "real"] = "mock"
    sop_source: Literal["local", "confluence", "both"] = "local"
    # cache = data/sops/_confluence only (offline); live = Confluence REST API
    sop_confluence_mode: Literal["cache", "live"] = "cache"
    loan_api: LoanApiConfig = Field(default_factory=LoanApiConfig)
    confluence: ConfluenceConfig = Field(default_factory=ConfluenceConfig)

    @model_validator(mode="before")
    @classmethod
    def _apply_legacy_mode(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        mode = data.get("mode")
        if mode is None:
            return data
        if data.get("loan_source") is None:
            data["loan_source"] = mode
        if data.get("sop_source") is None:
            data["sop_source"] = "both" if mode == "real" else "local"
        if mode == "real" and data.get("sop_confluence_mode") is None:
            data["sop_confluence_mode"] = "live"
        return data

    @model_validator(mode="after")
    def _legacy_mode_mirror(self) -> Self:
        # Keep mode populated for older callers that still read data.mode.
        if self.mode is None:
            object.__setattr__(self, "mode", self.loan_source)
        return self


class OllamaChatConfig(BaseModel):
    base_url: str = "http://localhost:11434"
    model_fast: str = "llama3.1:8b"
    model_accurate: str = "llama3.1:8b"


class AOAIChatConfig(BaseModel):
    endpoint: str = ""
    deployment_fast: str = "gpt-4o-mini"
    deployment_accurate: str = "gpt-4o"
    api_version: str = "2024-08-01-preview"


class OpenAIChatConfig(BaseModel):
    api_key: str = ""
    base_url: str | None = None
    model: str = "gpt-4o-mini"


class BedrockChatConfig(BaseModel):
    region: str = "us-east-1"
    model_id: str = "us.amazon.nova-pro-v1:0"
    # Named profile from ~/.aws/credentials or SSO (e.g. "dev")
    profile: str | None = None
    # --- Auth option A: Bedrock API key (bearer token, easiest for local dev) ---
    api_key: str | None = None
    # --- Auth option B: IAM credentials (leave None to use boto3 default chain) ---
    access_key_id: str | None = None
    secret_access_key: str | None = None
    session_token: str | None = None


class GeminiChatConfig(BaseModel):
    api_key: str = ""
    model: str = "gemini-2.5-flash"


class ChatConfig(BaseModel):
    provider: Literal["ollama", "aoai", "openai", "bedrock", "gemini"] = "bedrock"
    ollama: OllamaChatConfig = Field(default_factory=OllamaChatConfig)
    aoai: AOAIChatConfig | None = None
    openai: OpenAIChatConfig | None = None
    bedrock: BedrockChatConfig = Field(default_factory=BedrockChatConfig)
    gemini: GeminiChatConfig | None = None
    deterministic_by_default: bool = False


class AISearchConfig(BaseModel):
    endpoint: str = ""
    api_key: str = ""
    index: str = "sops"
    dimensions: int = 1536


class VectorStoreConfig(BaseModel):
    provider: Literal["ai_search", "pgvector"] = "pgvector"
    ai_search: AISearchConfig | None = None
    pgvector_dsn: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/loanops"
    pgvector_dimensions: int = 384


class AOAIEmbeddingConfig(BaseModel):
    endpoint: str = ""
    deployment: str = "text-embedding-3-large"
    api_version: str = "2024-08-01-preview"


class BedrockEmbeddingConfig(BaseModel):
    region: str = "us-west-2"
    model_id: str = "amazon.titan-embed-text-v2:0"
    profile: str | None = None
    dimensions: int = 1024
    api_key: str | None = None
    access_key_id: str | None = None
    secret_access_key: str | None = None
    session_token: str | None = None


class GeminiEmbeddingConfig(BaseModel):
    """Google Gemini embedding configuration."""

    api_key: str = ""
    model: str = "gemini-embedding-2"
    # api_key: str = Field(alias="GEMINI_API_KEY")
    # model: str = "gemini-embedding-2"


class EmbeddingConfig(BaseModel):
    provider: Literal["local_bge", "aoai", "gemini", "bedrock"] = "gemini"
    aoai: AOAIEmbeddingConfig | None = None
    gemini: GeminiEmbeddingConfig = Field(default_factory=GeminiEmbeddingConfig)
    bedrock: BedrockEmbeddingConfig = Field(default_factory=BedrockEmbeddingConfig)


class PiiConfig(BaseModel):
    provider: Literal["presidio", "stub"] = "presidio"
    mode: Literal["redact_audit_only", "tokenize"] = "redact_audit_only"


class SafetyConfig(BaseModel):
    provider: Literal["stub", "azure"] = "stub"


class AuditConfig(BaseModel):
    sink: Literal["jsonl", "appinsights"] = "jsonl"
    jsonl_dir: str = "./audit"


class SecretsConfig(BaseModel):
    provider: Literal["env", "keyvault"] = "env"


class LangfuseConfig(BaseModel):
    public_key: str = "pk-lf-local"
    secret_key: str = "sk-lf-local"
    host: str = "http://localhost:3000"
    flush_on_shutdown: bool = True
    # Separates prod MCP spans from offline eval scores (ADR-032 / L8).
    environment: str = "local"


class TelemetryConfig(BaseModel):
    provider: Literal["console", "appinsights", "langfuse"] = "console"
    langfuse: LangfuseConfig | None = None


class EvalStoreConfig(BaseModel):
    """L7–L9 eval system of record (ADR-032). Default jsonl = zero credentials."""

    provider: Literal["jsonl", "langfuse"] = "jsonl"
    jsonl_dir: str = "./out/eval_store"


class ToolsClientConfig(BaseModel):
    """Tools routing.

    ``mcp`` = Streamable HTTP client to ``packages.mcp_server`` (ADR-013). Product default.
    ``modular`` = in-process SSE OpenAPI catalog + docs (+ optional SQL). Single-process rollback.
    """

    provider: Literal["modular", "mcp"] = "mcp"


class PromptStoreConfig(BaseModel):
    provider: Literal["file", "promptflow"] = "file"
    file_base_dir: str = "./docs"


class SessionStoreConfig(BaseModel):
    provider: Literal["memory", "postgres"] = "memory"
    ttl_minutes: int = 60
    max_turns: int = 50
    postgres_dsn: str = "postgresql://postgres:postgres@localhost:5432/loanops"


class SwaggerLinkConfig(BaseModel):
    """One SSE app OpenAPI source (10+ apps = 10+ links)."""

    id: str
    label: str
    url: str


class SseConfig(BaseModel):
    """SSE OpenAPI gateway (packages.sse) — sole live data path for answers."""

    api_base_url: str = "https://corecomponentsapi.dev.pennymac.plaisse.com"
    api_key: str = ""
    use_fixture: bool = True
    fixture_path: str = ""
    # Prefer named links for many apps:
    # SSE__SWAGGER_LINKS=[{"id":"pennedocs","label":"PennEDocs","url":"https://.../swagger.json"},...]
    swagger_links: list[SwaggerLinkConfig] = Field(default_factory=list)
    # Shorthand: list of swagger URLs only (ids derived from hostname)
    swagger_urls: list[str] = Field(default_factory=list)
    # auto | registry | swagger_links | fixture. auto prefers an explicit
    # swagger list, then a registry that has a usable spec, then the fixture.
    catalog_source: Literal["auto", "registry", "swagger_links", "fixture"] = "auto"


class SqlServerConfig(BaseModel):
    """SQL Server for packages.db — requires ODBC Driver 18 + aioodbc when live."""

    fixture_mode: bool = True
    server: str = ""
    database: str = ""
    user: str = ""
    password: str = ""
    driver: str = "ODBC Driver 18 for SQL Server"


class RerankerConfig(BaseModel):
    provider: Literal["sentence_transformers"] = "sentence_transformers"
    model: str = "cross-encoder/ms-marco-MiniLM-L-6-v2"


class McpConfig(BaseModel):
    """Streamable HTTP MCP listener. Empty auth_token rejects every MCP call."""

    host: str = "127.0.0.1"
    port: int = 8001
    auth_token: str = ""
    role: str = "system"
    path: str = "/mcp"
    # Optional principal forwarded to SSE as x-loanops-* (audit + outbound headers).
    # Not a substitute for OBO; SSE__API_KEY remains the service bearer.
    principal_user: str = ""
    principal_tenant: str = ""
    # Default mcp.client_name on tool spans when initialize clientInfo is absent.
    client_name: str = "unknown"


class CapabilityKgConfig(BaseModel):
    """RDF capability knowledge graph (ADR-014 facade). Product truth is SPARQL store (ADR-026)."""

    enabled: bool = True
    namespace: str = "https://loanops.local/ontology/"
    approved_only: bool = False
    # Phase 9: cosine over embeddings.json; ignored unless enabled=true
    semantic: bool = False
    # Gap 1: require capability_id on call_sse_api (False = legacy operation_id demos)
    require_capability_bind: bool = False
    # Gap 2: enforce capability requiresPermission at MCP (flag-gated; default off).
    enforce_permissions: bool = False
    # Empty → role defaults from mcp_server.capability_authz (system/dev read set).
    allowed_permissions: list[str] = []


class EakgConfig(BaseModel):
    """Enterprise Application Knowledge Graph (ADR-015..019). Multi-repo shards."""

    workspace_dir: str = ".eakg-workspace"
    registry_path: str = "data/eakg/registry/repositories.yaml"
    shard_dir: str = "data/eakg"
    gitlab_host: str = "gitlab.pnmac.com"
    environment: Literal["local", "dev", "stage", "prod"] = "local"
    openapi_mode: Literal["static", "hybrid", "live"] = "hybrid"
    live_spec_token: str = ""
    confidence_threshold: float = 0.85
    auto_approve_structural: bool = True
    nightly_hour: int = 2
    review_stale_days: int = 14
    taac_config_path: str = ""
    # Source analysis: roslyn (primary) | regex (interim) | auto (roslyn then regex)
    extractor: Literal["auto", "roslyn", "regex"] = "auto"
    # Synthetic / redacted TAAC fixture for local/CI (never commit real secrets)
    taac_fixture_path: str = "data/eakg/fixtures/taac-client-config.redacted.json"
    # Default-on Graphify AST per app during sync/onboard (non-fatal; shard engineering/)
    engineering_graph: bool = True
    # ADR-029: LLM investigator over gap ledger (default off — deterministic only)
    investigate_agent: bool = False
    investigate_max_rounds: int = Field(default=8, ge=1, le=32)
    patterns_dir: str = "data/eakg/patterns"


class ApiIndexConfig(BaseModel):
    """Unified OpenAPI+EAKG vector index (ADR-024 / enterprise-app-scale P3+)."""

    enabled: bool = False
    namespace_prefix: str = "api_ops"
    app_shortlist_size: int = Field(default=5, ge=1, le=20)
    # Phase 5 (G9) — defaults safe; scheduler off until rolled out.
    stale_after_hours: int = 48
    scheduler_enabled: bool = False


class CredentialsConfig(BaseModel):
    """Per-app credential broker (enterprise-app-scale P4 / G8)."""

    provider: Literal["static", "mock", "auth0_m2m"] = "static"
    # App ids allowed to receive SSE__API_KEY as a shared bearer (NFR-010).
    static_shared_apps: list[str] = Field(default_factory=list)
    # Auth0 M2M + PNMAC requested_destination (Plaisse wiki algorithm).
    auth0_domain: str = "auth.dev.pennymac.plaisse.com"
    auth0_client_id: str = ""
    auth0_client_secret: str = ""
    auth0_audience: str = "https://pennymac"
    auth0_token_url: str = ""  # empty → https://{auth0_domain}/oauth/token


class GraphStoreConfig(BaseModel):
    """HTTP SPARQL graph store (ADR-026). Local GraphDB; AWS product = Neptune SigV4."""

    query_url: str = "http://localhost:7200/repositories/loanops"
    update_url: str = "http://localhost:7200/repositories/loanops/statements"
    auth_token: str = ""
    # none | bearer (GraphDB token) | sigv4 (Neptune; needs region + task role).
    auth_mode: Literal["none", "bearer", "sigv4"] = "none"
    region: str = ""  # empty → LLM bedrock region when auth_mode=sigv4
    timeout_seconds: int = Field(default=30, ge=1, le=300)


class EakgStoreConfig(BaseModel):
    """Non-graph EAKG artifacts (ADR-027): registry, interface, OpenAPI, ApiIndex ops.

    Product: ``backend=postgres`` (Neptune SPARQL + Postgres + pgvector; no repo file truth).
    Tests/offline: ``backend=file`` under ``file_shard_dir`` mirroring
    ``GraphDb/``, ``Postgres/``, ``Pgvector/``.
    """

    backend: Literal["file", "postgres"] = "file"
    # Empty → derive from VECTOR_STORE__PGVECTOR_DSN (strip +asyncpg).
    dsn: str = ""
    file_shard_dir: str = "data/pipeline_store"


class GraphRagConfig(BaseModel):
    """Doc GraphRAG summary routing (ADR-030 / doc-graphrag P4). Default off."""

    enabled: bool = False
    # File-mode mirror; product persists via EAKG artifact store (eakg_graphrag).
    artifact_dir: str = "data/pipeline_store/Postgres/graphrag"


class AgentRuntimeConfig(BaseModel):
    """Agent orchestration engine (ADR-031). Selected via AGENT_RUNTIME__PROVIDER."""

    provider: Literal["langgraph", "native", "mock"] = "langgraph"


class IssueTrackerConfig(BaseModel):
    """Read-only issue tracker provider (ADR-039). Selected via ISSUE_TRACKER__BACKEND.

    New env vars (require explicit approval before use in production):
      ISSUE_TRACKER__BACKEND=jira
      ISSUE_TRACKER__BASE_URL=https://your-org.atlassian.net
      ISSUE_TRACKER__TOKEN=<PAT or API token>  (never logged)
      ISSUE_TRACKER__USERNAME=<email>           (only for basic auth)
      ISSUE_TRACKER__AUTH_MODE=bearer|basic     (default: bearer)
      ISSUE_TRACKER__PROJECT_KEYS=ESC,FEE,...   (comma-separated; empty = all)
      ISSUE_TRACKER__API_VERSION=3              (2 for Server/DC, 3 for Cloud)
      ISSUE_TRACKER__TIMEOUT_SECONDS=30
    """

    backend: Literal["fixtures", "mock", "jira"] = "fixtures"
    fixtures_dir: str = "data/fixtures/jira"
    # Jira-specific fields (ignored when backend != "jira")
    base_url: str = ""
    token: str = ""  # PAT or API token — read from env, never stored in code
    username: str = ""  # Only for basic auth
    auth_mode: Literal["bearer", "basic"] = "bearer"
    project_keys: list[str] = Field(default_factory=list)
    api_version: str = "3"
    timeout_seconds: float = 30.0


class ScmConfig(BaseModel):
    """Read-only SCM provider (ADR-039). Selected via SCM__BACKEND.

    New env vars (require explicit approval before use in production):
      SCM__BACKEND=gitlab
      SCM__BASE_URL=https://gitlab.your-org.com
      SCM__TOKEN=<private token or OAuth bearer>  (never logged)
      SCM__AUTH_MODE=private_token|bearer          (default: private_token)
      SCM__PROJECT_IDS=10,20,...                   (comma-separated ints; empty = global)
      SCM__TIMEOUT_SECONDS=30
    """

    backend: Literal["fixtures", "mock", "gitlab"] = "fixtures"
    fixtures_dir: str = "data/fixtures/gitlab"
    # GitLab-specific fields (ignored when backend != "gitlab")
    base_url: str = ""
    token: str = ""  # Private token or bearer — read from env, never stored in code
    auth_mode: Literal["private_token", "bearer"] = "private_token"
    project_ids: list[int] = Field(default_factory=list)
    timeout_seconds: float = 30.0
    # ADR-041: webhook secret for POST /webhooks/gitlab/merge-request (disabled when empty)
    webhook_secret: SecretStr = Field(default_factory=lambda: SecretStr(""))
    webhook_max_bytes: int = 1_048_576


class PastExperienceConfig(BaseModel):
    """Past-experience link discovery configuration (ADR-041).

    New env var (approved under ADR-041):
      PAST_EXPERIENCE__JIRA_PROJECT_TO_GITLAB={"ESC": ["10"], "FEE": ["20"]}
    """

    jira_project_to_gitlab: dict[str, list[str]] = Field(default_factory=dict)
    max_http_calls_per_discovery: int = Field(default=30, ge=1, le=500)


class ExternalMcpConfig(BaseModel):
    """External Streamable HTTP MCP servers for DirectMCP comparison (ADR-042).

    Env vars (approved under ADR-042):
      EXTERNAL_MCP__ENABLED=false
      EXTERNAL_MCP__JIRA_URL=
      EXTERNAL_MCP__JIRA_AUDIENCE=jira_mcp
      EXTERNAL_MCP__JIRA_ALLOWED_TOOLS=[]
      EXTERNAL_MCP__GITLAB_URL=
      EXTERNAL_MCP__GITLAB_AUDIENCE=gitlab_mcp
      EXTERNAL_MCP__GITLAB_ALLOWED_TOOLS=[]
      EXTERNAL_MCP__TIMEOUT_SECONDS=30.0
    CredentialBroker application_ids are jira_mcp / gitlab_mcp → secrets
    APP_TOKEN_JIRA_MCP / APP_TOKEN_GITLAB_MCP. /chat arm=direct_mcp elevates
    tool scope to dev when AGENT_ROLE lacks wiki.jira/gitlab (ADR-042).
    """

    enabled: bool = False
    jira_url: str = ""
    jira_audience: str = "jira_mcp"
    jira_allowed_tools: list[str] = Field(default_factory=list)
    gitlab_url: str = ""
    gitlab_audience: str = "gitlab_mcp"
    gitlab_allowed_tools: list[str] = Field(default_factory=list)
    timeout_seconds: float = Field(default=30.0, gt=0)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_nested_delimiter="__",
        extra="forbid",
        case_sensitive=False,
    )

    data: DataConfig = Field(default_factory=DataConfig)
    llm: ChatConfig = Field(default_factory=ChatConfig)
    embedding: EmbeddingConfig = Field(default_factory=EmbeddingConfig)
    vector_store: VectorStoreConfig = Field(default_factory=VectorStoreConfig)
    pii: PiiConfig = Field(default_factory=PiiConfig)
    safety: SafetyConfig = Field(default_factory=SafetyConfig)
    audit: AuditConfig = Field(default_factory=AuditConfig)
    secrets: SecretsConfig = Field(default_factory=SecretsConfig)
    telemetry: TelemetryConfig = Field(default_factory=TelemetryConfig)
    eval_store: EvalStoreConfig = Field(default_factory=EvalStoreConfig)
    tools_client: ToolsClientConfig = Field(default_factory=ToolsClientConfig)
    prompt_store: PromptStoreConfig = Field(default_factory=PromptStoreConfig)
    session_store: SessionStoreConfig = Field(default_factory=SessionStoreConfig)
    reranker: RerankerConfig = Field(default_factory=RerankerConfig)
    sse: SseConfig = Field(default_factory=SseConfig)
    sql_server: SqlServerConfig = Field(default_factory=SqlServerConfig)
    mcp: McpConfig = Field(default_factory=McpConfig)
    capability_kg: CapabilityKgConfig = Field(default_factory=CapabilityKgConfig)
    eakg: EakgConfig = Field(default_factory=EakgConfig)
    api_index: ApiIndexConfig = Field(default_factory=ApiIndexConfig)
    credentials: CredentialsConfig = Field(default_factory=CredentialsConfig)
    graph_store: GraphStoreConfig = Field(default_factory=GraphStoreConfig)
    eakg_store: EakgStoreConfig = Field(default_factory=EakgStoreConfig)
    graphrag: GraphRagConfig = Field(default_factory=GraphRagConfig)
    agent_runtime: AgentRuntimeConfig = Field(default_factory=AgentRuntimeConfig)
    issue_tracker: IssueTrackerConfig = Field(default_factory=IssueTrackerConfig)
    scm: ScmConfig = Field(default_factory=ScmConfig)
    past_experience: PastExperienceConfig = Field(default_factory=PastExperienceConfig)
    external_mcp: ExternalMcpConfig = Field(default_factory=ExternalMcpConfig)
    agent_role: str = Field(default="system", validation_alias="AGENT_ROLE")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return a process-cached Settings instance (reads .env once).

    Call ``get_settings.cache_clear()`` in tests after mutating env vars.
    """
    return Settings()
