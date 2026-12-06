"""In-memory / mock providers for unit tests.

All mock implementations are re-exported from ``provider_contracts``.
Import from here in test code so the rest of the codebase never touches
concrete provider classes directly.
"""

from packages.common.providers.graph_store import FakeGraphStore
from provider_contracts.agent_runtime.mock import MockAgentRuntimeProvider
from provider_contracts.audit_sink.mock import MockAuditSinkProvider
from provider_contracts.content_safety.mock import MockContentSafetyProvider
from provider_contracts.credential_broker.mock import MockCredentialBroker
from provider_contracts.embedding.mock import MockEmbeddingProvider
from provider_contracts.llm.mock import MockLLMProvider
from provider_contracts.pii.mock import MockPiiProvider
from provider_contracts.prompt_store.mock import MockPromptStoreProvider
from provider_contracts.reranker.mock import MockRerankerProvider
from provider_contracts.secrets.mock import MockSecretsProvider
from provider_contracts.session_store.mock import MockSessionStoreProvider
from provider_contracts.eval_store.mock import MockEvalStoreProvider
from provider_contracts.issue_tracker.mock import MockIssueTrackerProvider
from provider_contracts.telemetry.mock import MockTelemetryProvider
from provider_contracts.tools_client.mock import MockToolsClientProvider
from provider_contracts.scm.mock import MockScmProvider
from provider_contracts.vector_store.mock import MockVectorStoreProvider

# Alias matching plan naming (InMemoryEvalStore).
InMemoryEvalStore = MockEvalStoreProvider

__all__ = [
    "MockLLMProvider",
    "MockEmbeddingProvider",
    "MockVectorStoreProvider",
    "MockPiiProvider",
    "MockContentSafetyProvider",
    "MockAuditSinkProvider",
    "MockSecretsProvider",
    "MockTelemetryProvider",
    "MockToolsClientProvider",
    "MockPromptStoreProvider",
    "MockSessionStoreProvider",
    "MockRerankerProvider",
    "MockCredentialBroker",
    "MockAgentRuntimeProvider",
    "FakeGraphStore",
    "MockEvalStoreProvider",
    "InMemoryEvalStore",
    "MockIssueTrackerProvider",
    "MockScmProvider",
]
