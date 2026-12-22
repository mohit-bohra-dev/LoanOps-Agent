"""Inbound GitLab webhook routes (ADR-041).

Hardening:
- Disabled (503, generic message) when webhook secret is unset so ``make demo`` stays zero-cred.
- SHA-256 digest before ``hmac.compare_digest`` of ``X-Gitlab-Token`` (equal-length compare).
- Pre-check ``Content-Length`` + streaming size cap (``SCM__WEBHOOK_MAX_BYTES``, default 1 MiB).
- Idempotent upsert into ``past-experience-links`` under sticky decision precedence.
- Returns post-upsert candidates so sticky human decisions are accurately reflected.
- Never creates stub ``past:Issue`` nodes for unknown issue keys.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Request
from packages.common.providers.factory import (
    get_graph_store,
    get_issue_tracker_provider,
    get_pii_provider,
    get_scm_provider,
)
from packages.common.settings import get_settings
from packages.eakg.link_discovery import LinkDiscoveryService

_logger = logging.getLogger(__name__)
router = APIRouter(prefix="/webhooks/gitlab", tags=["webhooks"])


def _verify_token(provided: str | None, expected: str) -> bool:
    if not provided:
        return False
    digest_provided = hashlib.sha256(provided.encode("utf-8")).digest()
    digest_expected = hashlib.sha256(expected.encode("utf-8")).digest()
    return hmac.compare_digest(digest_provided, digest_expected)


async def _read_bounded_body(request: Request, max_bytes: int) -> bytes:
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            if int(content_length) > max_bytes:
                raise HTTPException(
                    status_code=413,
                    detail="Webhook payload exceeds maximum allowed size.",
                )
        except ValueError:
            pass

    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(
                status_code=413,
                detail="Webhook payload exceeds maximum allowed size.",
            )
        chunks.append(chunk)
    return b"".join(chunks)


@router.post("/merge-request")
async def gitlab_merge_request_webhook(
    request: Request,
    x_gitlab_token: str | None = Header(default=None, alias="X-Gitlab-Token"),
) -> dict[str, Any]:
    cfg = get_settings()
    secret = cfg.scm.webhook_secret.get_secret_value()
    if not secret:
        raise HTTPException(
            status_code=503,
            detail="Webhook endpoint is not available.",
        )

    if not _verify_token(x_gitlab_token, secret):
        raise HTTPException(status_code=401, detail="Invalid X-Gitlab-Token header.")

    raw_body = await _read_bounded_body(request, cfg.scm.webhook_max_bytes)

    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=400, detail="Invalid JSON payload.") from exc

    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Webhook payload must be a JSON object.")

    object_kind = str(payload.get("object_kind") or "")
    if object_kind and object_kind != "merge_request":
        return {"status": "ignored", "reason": f"unsupported object_kind={object_kind}"}

    pii: Any | None = None
    try:
        pii = get_pii_provider()
    except Exception as exc:  # noqa: BLE001 — degrade with warning
        _logger.warning("PII provider unavailable during webhook ingest: %s", exc)

    lds = LinkDiscoveryService(
        get_issue_tracker_provider(),
        get_scm_provider(),
        graph_store=get_graph_store(),
        jira_project_to_gitlab=cfg.past_experience.jira_project_to_gitlab,
        max_http_calls=cfg.past_experience.max_http_calls_per_discovery,
        pii_provider=pii,
    )
    post_candidates = await lds.ingest_webhook_event(payload, persist=True)
    return {
        "status": "ok",
        "discovered": len(post_candidates),
        "links": [c.to_dict() for c in post_candidates],
    }
