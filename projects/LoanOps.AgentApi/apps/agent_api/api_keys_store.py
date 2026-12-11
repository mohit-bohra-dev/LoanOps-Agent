"""Process-local shared API key store for the Agent API.

Both ``mcp_routes`` and ``ontology_routes`` import this single module-level
store so a key registered via one surface (e.g. ``POST /ontology/keys``) is
verifiable from the other. Swap :class:`ApiKeyStore` for a Redis/DB-backed
store later without touching the routers.
"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException
from packages.sse.api_keys import ApiKeyStore

# One store per process. Register via POST /mcp/keys or POST /ontology/keys.
API_KEYS = ApiKeyStore()


def get_api_key_store() -> ApiKeyStore:
    return API_KEYS


def require_scope(x_api_key: str | None, scope: str) -> Any:
    """Verify ``X-API-Key`` against the shared store and enforce ``scope``."""
    if not x_api_key:
        raise HTTPException(status_code=401, detail="X-API-Key required")
    record = API_KEYS.verify(x_api_key)
    if record is None:
        raise HTTPException(status_code=401, detail="Invalid API key")
    if scope not in record.scopes:
        raise HTTPException(status_code=403, detail=f"missing scope: {scope}")
    return record


def resolve_actor(body_actor: str | None, record: Any) -> str:
    """Prefer API-key label when body omits actor or sends anonymous."""
    name = str(body_actor or "").strip()
    if not name or name.lower() == "anonymous":
        label = str(getattr(record, "label", "") or "").strip()
        return label or name or "anonymous"
    return name
