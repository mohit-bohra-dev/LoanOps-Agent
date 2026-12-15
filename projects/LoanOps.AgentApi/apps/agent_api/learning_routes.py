"""Conversation-to-Knowledge learnings routes (ADR-040)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal
from uuid import uuid4

from apps.agent_api.api_keys_store import require_scope, resolve_actor
from fastapi import APIRouter, Header, HTTPException, Query, Response
from packages.common.providers import AuditEvent
from packages.common.providers.factory import (
    get_audit_sink_provider,
    get_chat_provider,
    get_graph_store,
    get_pii_provider,
)
from packages.common.settings import get_settings
from packages.eakg.learnings import (
    LEARNINGS_PROPOSAL_REPO,
    LearningKind,
    LearningRecord,
    LearningSubmissionPayload,
    ReviewState,
    extract_learning_from_context,
    get_learning_record,
    list_learning_records,
    submit_learning,
    update_learning_review_state,
)
from packages.eakg.runtime import eakg_runtime
from packages.eakg.semantic.governance import GovernanceError, assert_decide_allowed
from pydantic import BaseModel

router = APIRouter(prefix="/learnings", tags=["learnings"])


class DecideLearningRequest(BaseModel):
    """Steward decision payload for a pending learning."""

    decision: Literal["approved", "rejected"]
    reviewer: str = "anonymous"
    note: str = ""


class ExtractLearningResponse(BaseModel):
    """Preview response from POST /learnings/extract (no side effects)."""

    candidate: LearningSubmissionPayload
    evidence_status: Literal["verified", "partial", "unverified"]
    potential_duplicates: list[dict[str, Any]]


def _require_review_or_publish(x_api_key: str | None) -> Any:
    try:
        return require_scope(x_api_key, "ontology.review")
    except HTTPException as exc:
        if exc.status_code == 403:
            return require_scope(x_api_key, "ontology.publish")
        raise


@router.post("/extract", response_model=ExtractLearningResponse)
async def extract_learning(
    payload: LearningSubmissionPayload,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> ExtractLearningResponse:
    """Extract, scrub, verify evidence, and check duplicates without persisting."""
    require_scope(x_api_key, "ontology.review")
    graph_store = get_graph_store()
    pii = get_pii_provider()
    chat = get_chat_provider()
    candidate, dupes, ev_status = await extract_learning_from_context(
        payload,
        graph_store=graph_store,
        chat_provider=chat,
        pii_provider=pii,
    )
    return ExtractLearningResponse(
        candidate=candidate,
        evidence_status=ev_status,
        potential_duplicates=[d.model_dump(mode="json") for d in dupes],
    )


@router.post("/submissions", response_model=LearningRecord, status_code=201)
async def create_learning_submission(
    payload: LearningSubmissionPayload,
    response: Response,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> LearningRecord:
    """Persist a developer-confirmed learning as pending_review."""
    key_record = require_scope(x_api_key, "ontology.review")
    if not payload.developer_confirmed:
        raise HTTPException(
            status_code=422,
            detail="developer_confirmed must be true before submitting a learning",
        )

    actor = resolve_actor(payload.context.submitted_by, key_record)
    updated_ctx = payload.context.model_copy(update={"submitted_by": actor})
    effective_payload = payload.model_copy(
        update={
            "context": updated_ctx,
            "idempotency_key": idempotency_key or payload.idempotency_key,
        }
    )

    _, _, arts = eakg_runtime(get_settings())
    graph_store = get_graph_store()
    pii = get_pii_provider()
    record = await submit_learning(
        effective_payload,
        artifact_store=arts,
        graph_store=graph_store,
        pii_provider=pii,
    )
    if record.deduplicated:
        response.status_code = 200
    else:
        await get_audit_sink_provider().emit(
            AuditEvent(
                event_id=uuid4().hex,
                event_type="learning.submitted",
                user_id=actor,
                session_id=record.context.session_id or None,
                payload={
                    "learning_id": record.learning_id,
                    "kind": record.kind,
                    "repository_id": record.context.repository_id,
                    "evidence_status": record.evidence_status,
                },
            )
        )
    return record


@router.get("", response_model=list[LearningRecord])
async def list_learnings(
    status: ReviewState | None = Query(default=None),  # noqa: B008
    kind: LearningKind | None = Query(default=None),  # noqa: B008
    repository_id: str | None = None,
) -> list[LearningRecord]:
    """List submitted learnings with optional status, kind, and repository filters."""
    _, _, arts = eakg_runtime(get_settings())
    return list_learning_records(
        artifact_store=arts,
        status=status,
        kind=kind,
        repository_id=repository_id,
    )


@router.get("/{learning_id}", response_model=LearningRecord)
async def get_learning(learning_id: str) -> LearningRecord:
    """Return one learning submission with full evidence and review state."""
    _, _, arts = eakg_runtime(get_settings())
    rec = get_learning_record(learning_id, artifact_store=arts)
    if rec is None:
        raise HTTPException(status_code=404, detail=f"Learning {learning_id} not found")
    return rec


@router.post("/{learning_id}/decide", response_model=LearningRecord)
async def decide_learning(
    learning_id: str,
    body: DecideLearningRequest,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> LearningRecord:
    """Approve or reject a pending learning (distinct human steward required)."""
    key_record = _require_review_or_publish(x_api_key)
    reviewer = resolve_actor(body.reviewer, key_record)
    _, _, arts = eakg_runtime(get_settings())
    rec = get_learning_record(learning_id, artifact_store=arts)
    if rec is None:
        raise HTTPException(status_code=404, detail=f"Learning {learning_id} not found")

    action = "approve" if body.decision == "approved" else "reject"
    try:
        assert_decide_allowed(
            action=action,
            reviewer=reviewer,
            candidate={"proposed_by": rec.context.submitted_by},
            domain=LEARNINGS_PROPOSAL_REPO,
            arts=arts,
        )
    except GovernanceError as exc:
        status_code = 403 if exc.code in ("reviewer_denied", "self_approval") else 400
        raise HTTPException(status_code=status_code, detail=str(exc)) from exc

    now = datetime.now(UTC).isoformat()
    updated = rec.model_copy(
        update={
            "review_state": body.decision,
            "reviewed_by": reviewer,
            "reviewed_at": now,
            "review_note": body.note,
            "updated_at": now,
        }
    )
    arts.append_decision(
        {
            "event": "learning.decision",
            "learning_id": learning_id,
            "action": action,
            "decision": body.decision,
            "reviewer": reviewer,
            "note": body.note,
            "timestamp": now,
        }
    )
    arts.put_kv(f"learning.record.{learning_id}", updated.model_dump(mode="json"))

    graph_store = get_graph_store()
    await update_learning_review_state(
        graph_store,
        learning_id,
        body.decision,
        reviewer=reviewer,
    )
    await get_audit_sink_provider().emit(
        AuditEvent(
            event_id=uuid4().hex,
            event_type="learning.decided",
            user_id=reviewer,
            session_id=rec.context.session_id or None,
            payload={
                "learning_id": learning_id,
                "action": action,
                "decision": body.decision,
                "submitted_by": rec.context.submitted_by,
            },
        )
    )
    return updated
