"""Provider factory functions â€” the DI layer.

Each ``get_*_provider()`` reads from ``Settings()`` and returns the
appropriate concrete implementation imported from ``provider_contracts``.

These are the **only** functions in LoanOps Agent_Demos that import concrete
provider classes.  Everything else programmes against the ABCs re-exported
from the sibling protocol modules.
"""

from __future__ import annotations

from functools import lru_cache

from packages.common.providers.base import ProviderConfigError
from packages.common.providers.loan_data import AbstractLoanDataProvider
from packages.common.providers.policy_source import AbstractPolicySourceProvider
from packages.common.providers.session_store import AbstractSessionStoreProvider
from packages.common.settings import Settings, get_settings

# ---------------------------------------------------------------------------
# Type imports (ABCs) — for return annotations only
# ---------------------------------------------------------------------------
from provider_contracts.agent_runtime import AbstractAgentRuntimeProvider
from provider_contracts.audit_sink import AbstractAuditSinkProvider
from provider_contracts.content_safety import AbstractContentSafetyProvider
from provider_contracts.credential_broker import AbstractCredentialBroker
from provider_contracts.embedding import AbstractEmbeddingProvider
from provider_contracts.eval_store import AbstractEvalStoreProvider
from provider_contracts.graph_store import AbstractGraphStore
from provider_contracts.issue_tracker import AbstractIssueTrackerProvider
from provider_contracts.llm import AbstractLLMProvider
from provider_contracts.pii import AbstractPiiProvider
from provider_contracts.prompt_store import AbstractPromptStoreProvider
from provider_contracts.reranker import AbstractRerankerProvider
from provider_contracts.scm import AbstractScmProvider
from provider_contracts.secrets import AbstractSecretsProvider
from provider_contracts.telemetry import AbstractTelemetryProvider
from provider_contracts.vector_store import AbstractVectorStoreProvider


def _get_settings() -> Settings:
    """Return a cached Settings instance — reads .env exactly once per process."""
    return get_settings()


# ── Data Providers ─────────────────────────────────────────────────────────
@lru_cache(maxsize=1)
def get_loan_data_provider() -> AbstractLoanDataProvider:
    """Return the configured loan data provider (DATA__LOAN_SOURCE)."""
    cfg = _get_settings()
    if cfg.data.loan_source == "real":
        from packages.common.providers.loan_data import RestApiLoanProvider

        return RestApiLoanProvider(cfg.data.loan_api)
    from packages.common.providers.loan_data import (
        FixtureLoanProvider,
        JsonFileLoanProvider,
        loan_fixtures_dir,
    )

    if loan_fixtures_dir() is not None:
        return FixtureLoanProvider()
    return JsonFileLoanProvider()


def _confluence_policy_provider(
    cfg: Settings,
) -> AbstractPolicySourceProvider:
    """Build Confluence SOP source from DATA__SOP_CONFLUENCE_MODE."""
    from packages.common.providers.policy_source import (
        ConfluencePolicyProvider,
        LocalFilePolicyProvider,
    )

    if cfg.data.sop_confluence_mode == "live":
        return ConfluencePolicyProvider(cfg.data.confluence)
    # Offline cache written by a prior live ingest
    return LocalFilePolicyProvider(sops_dir=cfg.data.confluence.artifact_dir)


@lru_cache(maxsize=1)
def get_policy_source_provider() -> AbstractPolicySourceProvider:
    """Return the configured policy source provider (DATA__SOP_SOURCE).

    local      → synthetic data/sops (excludes _confluence)
    confluence → Confluence only (cache or live per DATA__SOP_CONFLUENCE_MODE)
    both       → local + Confluence
    """
    cfg = _get_settings()
    from packages.common.providers.policy_source import (
        CompositePolicyProvider,
        LocalFilePolicyProvider,
    )

    local = LocalFilePolicyProvider()
    if cfg.data.sop_source == "local":
        return local
    confluence = _confluence_policy_provider(cfg)
    if cfg.data.sop_source == "confluence":
        return confluence
    return CompositePolicyProvider([local, confluence])


# ── Chat / LLM ─────────────────────────────────────────────────────────────
@lru_cache(maxsize=1)
def get_chat_provider() -> AbstractLLMProvider:
    """Return the configured chat (LLM) provider."""
    cfg = _get_settings()
    if cfg.llm.provider == "ollama":
        from provider_contracts.llm.ollama import OllamaProvider

        return OllamaProvider(
            base_url=cfg.llm.ollama.base_url,
            model=cfg.llm.ollama.model_fast,
        )
    if cfg.llm.provider == "aoai":
        from provider_contracts.llm.azure_openai import AzureOpenAIProvider

        if cfg.llm.aoai is None:
            raise ProviderConfigError("LLM__AOAI config section is required for 'aoai' provider")
        return AzureOpenAIProvider(
            endpoint=cfg.llm.aoai.endpoint,
            api_key="",  # Managed Identity in production; placeholder locally.
            deployment=cfg.llm.aoai.deployment_accurate,
            api_version=cfg.llm.aoai.api_version,
        )
    if cfg.llm.provider == "openai":
        from provider_contracts.llm.openai import OpenAIProvider

        if cfg.llm.openai is None:
            raise ProviderConfigError(
                "LLM__OPENAI config section is required for 'openai' provider"
            )
        return OpenAIProvider(
            api_key=cfg.llm.openai.api_key,
            model=cfg.llm.openai.model,
            base_url=cfg.llm.openai.base_url,
        )
    if cfg.llm.provider == "bedrock":
        from provider_contracts.llm.bedrock import BedrockProvider

        if cfg.llm.bedrock is None:
            raise ProviderConfigError(
                "LLM__BEDROCK config section is required for 'bedrock' provider"
            )
        return BedrockProvider(
            model_id=cfg.llm.bedrock.model_id,
            region=cfg.llm.bedrock.region,
            profile=cfg.llm.bedrock.profile,
            api_key=cfg.llm.bedrock.api_key,
            access_key_id=cfg.llm.bedrock.access_key_id,
            secret_access_key=cfg.llm.bedrock.secret_access_key,
            session_token=cfg.llm.bedrock.session_token,
        )
    if cfg.llm.provider == "gemini":
        from provider_contracts.llm.gemini import GeminiProvider

        if cfg.llm.gemini is None:
            raise ProviderConfigError(
                "LLM__GEMINI config section is required for 'gemini' provider"
            )
        return GeminiProvider(
            api_key=cfg.llm.gemini.api_key,
            model=cfg.llm.gemini.model,
        )
    raise ProviderConfigError(f"Unknown chat provider: {cfg.llm.provider}")


# â”€â”€ Embedding â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”
@lru_cache(maxsize=1)
def get_embedding_provider() -> AbstractEmbeddingProvider:
    """Return the configured embedding provider."""
    cfg = _get_settings()
    if cfg.embedding.provider == "local_bge":
        from provider_contracts.embedding.sentence_transformers import (
            SentenceTransformerEmbeddingProvider,
        )

        # this is very slow is it GPU or CPU ?
        return SentenceTransformerEmbeddingProvider(model_name="BAAI/bge-small-en-v1.5")
    if cfg.embedding.provider == "aoai":
        from provider_contracts.embedding.azure_openai import AzureOpenAIEmbeddingProvider

        if cfg.embedding.aoai is None:
            raise ProviderConfigError(
                "EMBEDDING__AOAI config section is required for 'aoai' provider"
            )
        return AzureOpenAIEmbeddingProvider(
            endpoint=cfg.embedding.aoai.endpoint,
            api_key="",  # Managed Identity in production.
            deployment=cfg.embedding.aoai.deployment,
            api_version=cfg.embedding.aoai.api_version,
        )
    if cfg.embedding.provider == "gemini":
        from provider_contracts.embedding.gemini import GeminiEmbeddingProvider

        if cfg.embedding.gemini is None:
            raise ProviderConfigError(
                "EMBEDDING__GEMINI config section is required for 'gemini' provider"
            )
        return GeminiEmbeddingProvider(
            api_key=cfg.embedding.gemini.api_key,
            model=cfg.embedding.gemini.model,
        )
    if cfg.embedding.provider == "bedrock":
        from provider_contracts.embedding.bedrock import BedrockEmbeddingProvider

        return BedrockEmbeddingProvider(
            model_id=cfg.embedding.bedrock.model_id,
            region=cfg.embedding.bedrock.region,
            profile=cfg.embedding.bedrock.profile,
            dimensions=cfg.embedding.bedrock.dimensions,
            api_key=cfg.embedding.bedrock.api_key,
            access_key_id=cfg.embedding.bedrock.access_key_id,
            secret_access_key=cfg.embedding.bedrock.secret_access_key,
            session_token=cfg.embedding.bedrock.session_token,
        )
    raise ProviderConfigError(f"Unknown embedding provider: {cfg.embedding.provider}")


# â”€â”€ Vector Store â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”
@lru_cache(maxsize=1)
def get_vector_store_provider() -> AbstractVectorStoreProvider:
    """Return the configured vector store provider."""
    cfg = _get_settings()
    if cfg.vector_store.provider == "ai_search":
        from provider_contracts.vector_store.azure_ai_search import (
            AzureAISearchVectorStoreProvider,
        )

        if cfg.vector_store.ai_search is None:
            raise ProviderConfigError(
                "VECTOR_STORE__AI_SEARCH config section is required for 'ai_search' provider"
            )
        return AzureAISearchVectorStoreProvider(
            endpoint=cfg.vector_store.ai_search.endpoint,
            api_key=cfg.vector_store.ai_search.api_key,
            index_name=cfg.vector_store.ai_search.index,
            embedding_dimensions=cfg.vector_store.ai_search.dimensions,
        )
    if cfg.vector_store.provider == "pgvector":
        from provider_contracts.vector_store.pgvector import PgVectorProvider
        from sqlalchemy.ext.asyncio import create_async_engine

        engine = create_async_engine(cfg.vector_store.pgvector_dsn)
        return PgVectorProvider(
            engine,
            dimensions=cfg.vector_store.pgvector_dimensions,
        )
    raise ProviderConfigError(f"Unknown vector store provider: {cfg.vector_store.provider}")


# â”€â”€ PII â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”
@lru_cache(maxsize=1)
def get_pii_provider() -> AbstractPiiProvider:
    """Return the configured PII provider."""
    cfg = _get_settings()
    if cfg.pii.provider == "presidio":
        from provider_contracts.pii.presidio import PresidioPiiProvider

        return PresidioPiiProvider()
    if cfg.pii.provider == "stub":
        from provider_contracts.pii.mock import MockPiiProvider

        return MockPiiProvider()
    raise ProviderConfigError(f"Unknown PII provider: {cfg.pii.provider}")


# â”€â”€ Content Safety â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
@lru_cache(maxsize=1)
def get_content_safety_provider() -> AbstractContentSafetyProvider:
    """Return the configured content safety provider."""
    cfg = _get_settings()
    if cfg.safety.provider == "stub":
        from provider_contracts.content_safety.rule_based import (
            RuleBasedContentSafetyProvider,
        )

        return RuleBasedContentSafetyProvider()
    if cfg.safety.provider == "azure":
        raise ProviderConfigError(
            "Azure Content Safety provider not yet implemented in provider_contracts"
        )
    raise ProviderConfigError(f"Unknown safety provider: {cfg.safety.provider}")


# â”€â”€ Audit Sink â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â
@lru_cache(maxsize=1)
def get_audit_sink_provider() -> AbstractAuditSinkProvider:
    """Return the configured audit sink provider."""
    cfg = _get_settings()
    if cfg.audit.sink == "jsonl":
        from provider_contracts.audit_sink.jsonl import JsonlAuditSinkProvider

        return JsonlAuditSinkProvider(directory=cfg.audit.jsonl_dir)
    if cfg.audit.sink == "appinsights":
        raise ProviderConfigError(
            "App Insights audit sink not yet implemented in provider_contracts"
        )
    raise ProviderConfigError(f"Unknown audit sink: {cfg.audit.sink}")


# â”€â”€ Secrets â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â
@lru_cache(maxsize=1)
def get_secrets_provider() -> AbstractSecretsProvider:
    """Return the configured secrets provider."""
    cfg = _get_settings()
    if cfg.secrets.provider == "env":
        from provider_contracts.secrets.env import EnvSecretsProvider

        return EnvSecretsProvider()
    if cfg.secrets.provider == "keyvault":
        raise ProviderConfigError(
            "Key Vault secrets provider not yet implemented in provider_contracts"
        )
    raise ProviderConfigError(f"Unknown secrets provider: {cfg.secrets.provider}")


# â”€â”€ Telemetry â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”
@lru_cache(maxsize=1)
def get_telemetry_provider() -> AbstractTelemetryProvider:
    """Return the configured telemetry provider."""
    cfg = _get_settings()
    if cfg.telemetry.provider == "console":
        from provider_contracts.telemetry.console import ConsoleTelemetryProvider

        return ConsoleTelemetryProvider()
    if cfg.telemetry.provider == "langfuse":
        from provider_contracts.telemetry.langfuse import LangfuseTelemetryProvider

        if cfg.telemetry.langfuse is None:
            raise ProviderConfigError(
                "TELEMETRY__LANGFUSE config section is required for 'langfuse' provider"
            )
        return LangfuseTelemetryProvider(
            public_key=cfg.telemetry.langfuse.public_key,
            secret_key=cfg.telemetry.langfuse.secret_key,
            host=cfg.telemetry.langfuse.host,
            environment=cfg.telemetry.langfuse.environment,
        )
    if cfg.telemetry.provider == "appinsights":
        raise ProviderConfigError(
            "App Insights telemetry provider not yet implemented in provider_contracts"
        )
    raise ProviderConfigError(f"Unknown telemetry provider: {cfg.telemetry.provider}")


@lru_cache(maxsize=1)
def get_eval_store_provider() -> AbstractEvalStoreProvider:
    """Return the configured eval store (ADR-032; 17th get_*)."""
    cfg = _get_settings()
    if cfg.eval_store.provider == "jsonl":
        from provider_contracts.eval_store.jsonl import JsonlEvalStoreProvider

        return JsonlEvalStoreProvider(directory=cfg.eval_store.jsonl_dir)
    if cfg.eval_store.provider == "langfuse":
        from provider_contracts.eval_store.langfuse import LangfuseEvalStoreProvider

        lf = cfg.telemetry.langfuse
        if lf is None:
            raise ProviderConfigError(
                "TELEMETRY__LANGFUSE config required when EVAL_STORE__PROVIDER=langfuse"
            )
        return LangfuseEvalStoreProvider(
            public_key=lf.public_key,
            secret_key=lf.secret_key,
            host=lf.host,
            environment=lf.environment,
        )
    raise ProviderConfigError(f"Unknown eval_store provider: {cfg.eval_store.provider}")


@lru_cache(maxsize=1)
def get_prompt_store_provider() -> AbstractPromptStoreProvider:
    """Return the configured prompt store provider."""
    cfg = _get_settings()
    if cfg.prompt_store.provider == "file":
        from provider_contracts.prompt_store.file import FilePromptStoreProvider

        return FilePromptStoreProvider(base_dir=cfg.prompt_store.file_base_dir)
    if cfg.prompt_store.provider == "promptflow":
        raise ProviderConfigError(
            "Prompt Flow prompt store not yet implemented in provider_contracts"
        )
    raise ProviderConfigError(f"Unknown prompt store provider: {cfg.prompt_store.provider}")


# â”€â”€ Session Store â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â
@lru_cache(maxsize=1)
def get_session_store_provider() -> AbstractSessionStoreProvider:
    """Return the configured session store provider."""
    cfg = _get_settings()
    if cfg.session_store.provider == "memory":
        from provider_contracts.session_store.memory import InMemorySessionStoreProvider

        return InMemorySessionStoreProvider(
            ttl_minutes=cfg.session_store.ttl_minutes,
            max_turns=cfg.session_store.max_turns,
        )
    if cfg.session_store.provider == "postgres":
        from provider_contracts.session_store.postgres import PostgresSessionStoreProvider

        return PostgresSessionStoreProvider(
            cfg.session_store.postgres_dsn,
            ttl_minutes=cfg.session_store.ttl_minutes,
            max_turns=cfg.session_store.max_turns,
        )
    raise ProviderConfigError(f"Unknown session store provider: {cfg.session_store.provider}")


# â”€â”€ Re-ranker â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”
@lru_cache(maxsize=1)
def get_reranker_provider() -> AbstractRerankerProvider:
    """Return the configured re-ranker provider."""
    cfg = _get_settings()
    if cfg.reranker.provider == "sentence_transformers":
        from provider_contracts.reranker.sentence_transformers import (
            SentenceTransformerRerankerProvider,
        )

        return SentenceTransformerRerankerProvider(model_name=cfg.reranker.model)
    raise ProviderConfigError(f"Unknown re-ranker provider: {cfg.reranker.provider}")


# ── Credential broker (14th get_*) ─────────────────────────────────────────
@lru_cache(maxsize=1)
def get_credential_broker() -> AbstractCredentialBroker:
    """Return the configured credential broker (CREDENTIALS__PROVIDER)."""
    cfg = _get_settings()
    from provider_contracts.credential_broker import (
        Auth0M2MCredentialBroker,
        CachingCredentialBroker,
        MockCredentialBroker,
        PreferStaticCredentialBroker,
        StaticCredentialBroker,
    )

    if cfg.credentials.provider == "static":
        return CachingCredentialBroker(
            StaticCredentialBroker(
                get_secrets_provider(),
                shared_token=cfg.sse.api_key,
                shared_apps=set(cfg.credentials.static_shared_apps),
            )
        )
    if cfg.credentials.provider == "mock":
        return CachingCredentialBroker(MockCredentialBroker({}))
    if cfg.credentials.provider == "auth0_m2m":
        import importlib

        from packages.common.auth0_destination import resolve_destination

        # Avoid hard ProjectReference on loanops-eakg (would cycle Common↔Eakg).
        eakg_runtime = importlib.import_module("packages.eakg.runtime").eakg_runtime

        cred = cfg.credentials
        if not cred.auth0_client_id or not cred.auth0_client_secret:
            raise ProviderConfigError(
                "CREDENTIALS__PROVIDER=auth0_m2m requires "
                "CREDENTIALS__AUTH0_CLIENT_ID and CREDENTIALS__AUTH0_CLIENT_SECRET"
            )
        token_url = cred.auth0_token_url.strip() or (
            f"https://{cred.auth0_domain.rstrip('/')}/oauth/token"
        )
        registry, _store, _arts = eakg_runtime(cfg)
        destinations: dict[str, str] = {}
        for record in registry.list_active(cfg.eakg.environment):
            env = record.environments.get(cfg.eakg.environment)
            if env is None or not env.base_url:
                continue
            destinations[record.application_id] = resolve_destination(env.base_url)
        # APP_TOKEN_* (e.g. jira_mcp / gitlab_mcp) wins before Auth0 destinations (ADR-042).
        static = StaticCredentialBroker(
            get_secrets_provider(),
            shared_token=cfg.sse.api_key,
            shared_apps=set(cfg.credentials.static_shared_apps),
        )
        m2m = Auth0M2MCredentialBroker(
            token_url=token_url,
            client_id=cred.auth0_client_id,
            client_secret=cred.auth0_client_secret,
            audience=cred.auth0_audience or "https://pennymac",
            destinations=destinations,
        )
        return CachingCredentialBroker(PreferStaticCredentialBroker(static, m2m))
    raise ProviderConfigError(f"Unknown credentials provider: {cfg.credentials.provider}")


# ── Graph store (15th get_*) — ADR-026 ─────────────────────────────────────
@lru_cache(maxsize=1)
def get_graph_store() -> AbstractGraphStore:
    """Return the HTTP SPARQL graph store (GRAPH_STORE__*)."""
    from provider_contracts.graph_store.sparql_http import HttpSparqlGraphStore

    settings = _get_settings()
    cfg = settings.graph_store
    region = cfg.region.strip()
    if cfg.auth_mode == "sigv4" and not region:
        region = settings.llm.bedrock.region if settings.llm.bedrock else "us-east-1"
    return HttpSparqlGraphStore(
        query_url=cfg.query_url,
        update_url=cfg.update_url,
        auth_token=cfg.auth_token,
        auth_mode=cfg.auth_mode,
        region=region,
        timeout_seconds=cfg.timeout_seconds,
    )


# ── Agent runtime (16th get_*) — ADR-031 ───────────────────────────────────
@lru_cache(maxsize=1)
def get_agent_runtime_provider() -> AbstractAgentRuntimeProvider:
    """Return the configured agent runtime (AGENT_RUNTIME__PROVIDER).

    Stateless adapter: pass ``llm`` / ``tools`` / ``validator`` into ``run()``.
    """
    cfg = _get_settings()
    if cfg.agent_runtime.provider == "langgraph":
        try:
            from provider_contracts.agent_runtime.langgraph import (
                LangGraphAgentRuntimeProvider,
            )

            return LangGraphAgentRuntimeProvider()
        except ImportError:
            from provider_contracts.agent_runtime.native import (
                NativeLoopAgentRuntimeProvider,
            )

            return NativeLoopAgentRuntimeProvider()
    if cfg.agent_runtime.provider == "native":
        from provider_contracts.agent_runtime.native import NativeLoopAgentRuntimeProvider

        return NativeLoopAgentRuntimeProvider()
    if cfg.agent_runtime.provider == "mock":
        from provider_contracts.agent_runtime.mock import MockAgentRuntimeProvider

        return MockAgentRuntimeProvider()
    raise ProviderConfigError(f"Unknown agent runtime provider: {cfg.agent_runtime.provider}")


# ── Issue tracker (17th get_*) — ADR-039 ────────────────────────────────────
@lru_cache(maxsize=1)
def get_issue_tracker_provider() -> AbstractIssueTrackerProvider:
    """Return the configured read-only issue tracker provider (ISSUE_TRACKER__*)."""
    cfg = _get_settings().issue_tracker
    if cfg.backend == "fixtures":
        from provider_contracts.issue_tracker.fixture import FixtureIssueTrackerProvider

        return FixtureIssueTrackerProvider(fixtures_dir=cfg.fixtures_dir)
    if cfg.backend == "mock":
        from provider_contracts.issue_tracker.mock import MockIssueTrackerProvider

        return MockIssueTrackerProvider()
    if cfg.backend == "jira":
        from provider_contracts.issue_tracker.jira import JiraIssueTrackerProvider

        if not cfg.base_url:
            raise ProviderConfigError(
                "ISSUE_TRACKER__BASE_URL is required when ISSUE_TRACKER__BACKEND=jira"
            )
        if not cfg.token:
            raise ProviderConfigError(
                "ISSUE_TRACKER__TOKEN is required when ISSUE_TRACKER__BACKEND=jira"
            )
        return JiraIssueTrackerProvider(
            base_url=cfg.base_url,
            token=cfg.token,
            project_keys=list(cfg.project_keys),
            auth_mode=cfg.auth_mode,
            username=cfg.username,
            timeout_seconds=cfg.timeout_seconds,
            api_version=cfg.api_version,
        )
    raise ProviderConfigError(f"Unknown issue tracker backend: {cfg.backend}")


# ── SCM (18th get_*) — ADR-039 ──────────────────────────────────────────────
@lru_cache(maxsize=1)
def get_scm_provider() -> AbstractScmProvider:
    """Return the configured read-only SCM provider (SCM__*)."""
    cfg = _get_settings().scm
    if cfg.backend == "fixtures":
        from provider_contracts.scm.fixture import FixtureScmProvider

        return FixtureScmProvider(fixtures_dir=cfg.fixtures_dir)
    if cfg.backend == "mock":
        from provider_contracts.scm.mock import MockScmProvider

        return MockScmProvider()
    if cfg.backend == "gitlab":
        from provider_contracts.scm.gitlab import GitLabScmProvider

        if not cfg.base_url:
            raise ProviderConfigError("SCM__BASE_URL is required when SCM__BACKEND=gitlab")
        if not cfg.token:
            raise ProviderConfigError("SCM__TOKEN is required when SCM__BACKEND=gitlab")
        return GitLabScmProvider(
            base_url=cfg.base_url,
            token=cfg.token,
            project_ids=list(cfg.project_ids),
            auth_mode=cfg.auth_mode,
            timeout_seconds=cfg.timeout_seconds,
        )
    raise ProviderConfigError(f"Unknown SCM backend: {cfg.backend}")
