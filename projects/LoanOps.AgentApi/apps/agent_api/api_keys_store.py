"""Process-local shared API key store for the Agent API.

Both ``mcp_routes`` and ``ontology_routes`` import this single module-level
store so a key registered via one surface (e.g. ``POST /ontology/keys``) is
verifiable from the other. Swap :class:`ApiKeyStore` for a Redis/DB-backed
store later without touching the routers.
"""

from __future__ import annotations

from packages.sse.api_keys import ApiKeyStore

# One store per process. Register via POST /mcp/keys or POST /ontology/keys.
API_KEYS = ApiKeyStore()


def get_api_key_store() -> ApiKeyStore:
    return API_KEYS
