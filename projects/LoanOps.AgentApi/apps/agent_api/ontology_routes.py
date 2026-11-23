"""Ontology governance routes (ADR-035 Phase 2).

Read routes are open; mutating routes require an ``X-API-Key`` carrying the
``ontology.review`` scope (decide) or ``ontology.publish`` scope (publish /
rollback). Keys are verified against the shared process-local store.
"""

from __future__ import annotations

from typing import Any

from apps.agent_api.api_keys_store import get_api_key_store
from fastapi import APIRouter, Header, HTTPException, Query
from packages.eakg import ontology_review as review
from packages.eakg.ontology_review import RevisionConflict
from pydantic import BaseModel, Field

router = APIRouter(prefix="/ontology", tags=["ontology"])

_API_KEYS = get_api_key_store()


def _require_scope(x_api_key: str | None, scope: str) -> None:
    if not x_api_key:
        raise HTTPException(status_code=401, detail="X-API-Key required")
    record = _API_KEYS.verify(x_api_key)
    if record is None:
        raise HTTPException(status_code=401, detail="Invalid API key")
    if scope not in record.scopes:
        raise HTTPException(status_code=403, detail=f"missing scope: {scope}")


class RegisterKeyRequest(BaseModel):
    label: str = "ontology-client"
    scopes: list[str] = Field(
        default_factory=lambda: ["ontology.review", "ontology.publish"]
    )


class DecideRequest(BaseModel):
    action: str
    reviewer: str = "anonymous"
    expected_revision: int = 0
    patch: dict[str, Any] | None = None
    merge_into: str | None = None
    domain: str | None = None


class PublishRequest(BaseModel):
    reviewer: str = "anonymous"


class RollbackRequest(BaseModel):
    version: str
    reviewer: str = "anonymous"


@router.get("/domains")
async def get_domains() -> dict[str, Any]:
    return {"domains": review.list_domains()}


@router.get("/candidates")
async def get_candidates(
    domain: str = Query(...),
    status: str | None = Query(default=None),
) -> dict[str, Any]:
    return {"domain": domain, "candidates": review.list_candidates(domain, status)}


@router.post("/candidates/{candidate_id}/decide")
async def post_decide(
    candidate_id: str,
    body: DecideRequest,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> dict[str, Any]:
    _require_scope(x_api_key, "ontology.review")
    try:
        result = review.decide(
            candidate_id,
            body.action,
            reviewer=body.reviewer,
            expected_revision=body.expected_revision,
            patch=body.patch,
            merge_into=body.merge_into,
            domain=body.domain,
        )
    except RevisionConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"status": "ok", "candidate": result}


@router.post("/domains/{domain}/publish")
async def post_publish(
    domain: str,
    body: PublishRequest,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> dict[str, Any]:
    _require_scope(x_api_key, "ontology.publish")
    return review.publish(domain, reviewer=body.reviewer)


@router.post("/domains/{domain}/rollback")
async def post_rollback(
    domain: str,
    body: RollbackRequest,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> dict[str, Any]:
    _require_scope(x_api_key, "ontology.publish")
    return review.rollback(domain, body.version, reviewer=body.reviewer)


@router.post("/keys")
async def register_ontology_key(body: RegisterKeyRequest) -> dict[str, Any]:
    raw, record = _API_KEYS.register(body.label, body.scopes)
    return {
        "api_key": raw,
        "key_id": record.key_id,
        "scopes": record.scopes,
        "created_at": record.created_at,
    }
