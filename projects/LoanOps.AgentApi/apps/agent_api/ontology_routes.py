"""Ontology / semantic governance routes (ADR-035 / ADR-036).

Read routes are open; mutating routes require an ``X-API-Key`` carrying the
``ontology.review`` scope (decide) or ``ontology.publish`` scope (publish /
rollback / discover). ``ontology.admin`` is required to upsert governance.
Keys are verified against the shared process-local store.
"""

from __future__ import annotations

from typing import Any

from apps.agent_api.api_keys_store import get_api_key_store
from fastapi import APIRouter, Header, HTTPException, Query
from packages.eakg import ontology_review as review
from packages.eakg.ontology_review import RevisionConflict
from packages.eakg.semantic import release as sem_release
from packages.eakg.semantic.governance import (
    GovernanceError,
    candidate_history,
    domain_changelog,
    get_governance,
    put_governance,
)
from packages.eakg.semantic.state import LAYERS
from pydantic import BaseModel, Field

router = APIRouter(prefix="/ontology", tags=["ontology"])

_API_KEYS = get_api_key_store()


def _require_scope(x_api_key: str | None, scope: str) -> Any:
    if not x_api_key:
        raise HTTPException(status_code=401, detail="X-API-Key required")
    record = _API_KEYS.verify(x_api_key)
    if record is None:
        raise HTTPException(status_code=401, detail="Invalid API key")
    if scope not in record.scopes:
        raise HTTPException(status_code=403, detail=f"missing scope: {scope}")
    return record


def _resolve_reviewer(body_reviewer: str | None, record: Any) -> str:
    """Prefer API-key label when body omits reviewer or sends anonymous."""
    name = str(body_reviewer or "").strip()
    if not name or name.lower() == "anonymous":
        label = str(getattr(record, "label", "") or "").strip()
        return label or name or "anonymous"
    return name


class RegisterKeyRequest(BaseModel):
    label: str = "ontology-client"
    scopes: list[str] = Field(
        default_factory=lambda: [
            "ontology.review",
            "ontology.publish",
            "ontology.admin",
        ]
    )


class DecideRequest(BaseModel):
    action: str
    reviewer: str = "anonymous"
    expected_revision: int = 0
    patch: dict[str, Any] | None = None
    merge_into: str | None = None
    domain: str | None = None
    reason: str | None = None
    comment: str | None = None
    rationale: str | None = None


class PublishRequest(BaseModel):
    reviewer: str = "anonymous"
    strict_definitions: bool | None = None


class RollbackRequest(BaseModel):
    version: str
    reviewer: str = "anonymous"


class DiscoverRequest(BaseModel):
    domain: str = "escrow"
    layer: str = "vocabulary"
    dry_run: bool = False
    max_sections: int = 50
    triggered_by: str = "anonymous"


class GovernancePutRequest(BaseModel):
    owners: dict[str, list[str]] | list[str] = Field(
        default_factory=lambda: {"*": list[str]()}
    )
    reviewers: list[str] = Field(default_factory=list)
    created_by: str = "anonymous"
    style_guide: dict[str, Any] | None = None
    strict_definitions: bool | None = None


class CompetencyAddRequest(BaseModel):
    question: str
    sparql: str | None = None
    expected: str | None = None
    author: str = "anonymous"
    key_terms: list[str] = Field(default_factory=list)


@router.get("/domains")
async def get_domains() -> dict[str, Any]:
    return {"domains": review.list_domains()}


@router.get("/candidates")
async def get_candidates(
    domain: str = Query(...),
    status: str | None = Query(default=None),
    layer: str | None = Query(default=None),
) -> dict[str, Any]:
    if layer and layer not in LAYERS:
        raise HTTPException(status_code=400, detail=f"unknown layer: {layer}")
    if layer and layer != "ontology":
        states = sem_release.rebuild(sem_release._store(None), domain, layer=layer)
        rows = [s.to_dict() for s in states.values()]
        if status:
            want = {status}
            if status == "pending_review":
                want.add("proposed")
            if status == "proposed":
                want.add("pending_review")
            rows = [r for r in rows if r.get("status") in want]
        rows.sort(key=lambda r: (r.get("kind") or "", r.get("normalized_label") or ""))
        return {"domain": domain, "layer": layer, "candidates": rows}
    rows = review.list_candidates(domain, status)
    if layer == "ontology":
        rows = [r for r in rows if (r.get("layer") or "ontology") == "ontology"]
    return {"domain": domain, "layer": layer or "ontology", "candidates": rows}


@router.get("/candidates/{candidate_id}")
async def get_candidate(
    candidate_id: str,
    domain: str | None = Query(default=None),
) -> dict[str, Any]:
    domains = [domain] if domain else review.list_domains()
    for d in domains:
        if not d:
            continue
        states = sem_release.rebuild(sem_release._store(None), d)
        st = states.get(candidate_id)
        if st is not None:
            return {"candidate": st.to_dict()}
        for row in review.list_candidates(d):
            if row.get("candidate_id") == candidate_id:
                return {"candidate": row}
    raise HTTPException(status_code=404, detail=f"unknown candidate: {candidate_id}")


@router.get("/candidates/{candidate_id}/history")
async def get_candidate_history(
    candidate_id: str,
    domain: str | None = Query(default=None),
) -> dict[str, Any]:
    events = candidate_history(candidate_id, domain=domain)
    return {"candidate_id": candidate_id, "domain": domain, "events": events}


@router.post("/candidates/{candidate_id}/decide")
async def post_decide(
    candidate_id: str,
    body: DecideRequest,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> dict[str, Any]:
    record = _require_scope(x_api_key, "ontology.review")
    reviewer = _resolve_reviewer(body.reviewer, record)
    try:
        result = review.decide(
            candidate_id,
            body.action,
            reviewer=reviewer,
            expected_revision=body.expected_revision,
            patch=body.patch,
            merge_into=body.merge_into,
            domain=body.domain,
            reason=body.reason,
            comment=body.comment,
            rationale=body.rationale,
        )
    except RevisionConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except GovernanceError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"status": "ok", "candidate": result, "reviewer": reviewer}


@router.get("/domains/{domain}/diff")
async def get_diff(
    domain: str,
    from_version: str = Query(..., alias="from"),
    to_version: str = Query(..., alias="to"),
) -> dict[str, Any]:
    return sem_release.diff_releases(
        sem_release._store(None), domain, from_version, to_version
    )


@router.get("/domains/{domain}/releases")
async def get_releases(domain: str) -> dict[str, Any]:
    return sem_release.list_releases(domain)


@router.get("/domains/{domain}/sense-suggestions")
async def get_sense_suggestions(
    domain: str,
    candidate_id: str | None = Query(default=None),
) -> dict[str, Any]:
    """Advisory sense suggestions for vocabulary-triaged candidates (never auto-merges).

    Pass ``candidate_id`` to compute for one candidate (preferred — avoids O(n)
    embedding work on every Studio list refresh).
    """
    from packages.eakg.semantic.sense_suggestions import suggest_senses

    store = sem_release.get_semantic_store()
    states = sem_release.rebuild(store, domain, layer="vocabulary")
    approved = [s for s in states.values() if s.status in {"approved", "modified"}]
    suggestions_by_candidate: dict[str, list[dict[str, Any]]] = {}
    targets = (
        {candidate_id: states[candidate_id]}
        if candidate_id and candidate_id in states
        else states
    )
    for cid, cand in targets.items():
        sugg = await suggest_senses(cand, approved_concepts=approved)
        if sugg:
            suggestions_by_candidate[cid] = sugg
    return {
        "domain": domain,
        "candidate_id": candidate_id,
        "candidate_count": len(suggestions_by_candidate),
        "suggestions_by_candidate": suggestions_by_candidate,
    }


@router.get("/concepts/resolve")
async def resolve_concept(
    term: str = Query(..., min_length=1),
    domain: str | None = Query(default=None),
    department: str | None = Query(default=None),
    application: str | None = Query(default=None),
    process: str | None = Query(default=None),
    include_candidates: bool = Query(default=False),
) -> dict[str, Any]:
    """Resolve a term + context from active published packs (query service only)."""
    from packages.eakg.semantic.concept_resolve import resolve_concepts

    return resolve_concepts(
        term,
        domain=domain,
        department=department,
        application=application,
        process=process,
        include_candidates=include_candidates,
    )


@router.get("/domains/{domain}/artifact")
async def get_artifact(
    domain: str,
    version: str | None = Query(default=None),
    layer: str | None = Query(default=None),
    format: str = Query(default="turtle"),  # noqa: A002 — query param name
) -> dict[str, Any]:
    if layer and layer not in LAYERS:
        raise HTTPException(status_code=400, detail=f"unknown layer: {layer}")
    try:
        return sem_release.serialize_artifact(
            domain, version=version, layer=layer, fmt=format
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/domains/{domain}/taxonomy")
async def get_taxonomy(domain: str) -> dict[str, Any]:
    rows = [
        s.to_dict()
        for s in sem_release.rebuild(
            sem_release._store(None), domain, layer="taxonomy"
        ).values()
        if s.status in {"approved", "modified", "proposed"}
        or s.to_dict().get("status") == "pending_review"
    ]
    return {"domain": domain, "edges": rows}


@router.get("/domains/{domain}/metadata-schema")
async def get_metadata_schema(domain: str) -> dict[str, Any]:
    rows = [
        s.to_dict()
        for s in sem_release.rebuild(
            sem_release._store(None), domain, layer="metadata_schema"
        ).values()
    ]
    return {"domain": domain, "fields": rows}


@router.get("/domains/{domain}/governance")
async def get_domain_governance(domain: str) -> dict[str, Any]:
    gov = get_governance(domain)
    return {"domain": domain, "governance": gov, "configured": gov is not None}


@router.put("/domains/{domain}/governance")
async def put_domain_governance(
    domain: str,
    body: GovernancePutRequest,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> dict[str, Any]:
    record = _require_scope(x_api_key, "ontology.admin")
    created_by = _resolve_reviewer(body.created_by, record)
    try:
        gov = put_governance(
            domain,
            owners=body.owners,
            reviewers=body.reviewers,
            created_by=created_by,
            style_guide=body.style_guide,
            strict_definitions=body.strict_definitions,
        )
    except GovernanceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"domain": domain, "governance": gov}


@router.get("/domains/{domain}/changelog")
async def get_domain_changelog(
    domain: str,
    limit: int = Query(default=100, ge=1, le=500),
) -> dict[str, Any]:
    return {"domain": domain, "entries": domain_changelog(domain, limit=limit)}


@router.get("/domains/{domain}/validation")
async def get_domain_validation(domain: str) -> dict[str, Any]:
    from packages.eakg.semantic.validation import build_validation_matrix

    return build_validation_matrix(domain)


@router.post("/domains/{domain}/assist")
async def post_domain_assist(
    domain: str,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    dry_run: bool = Query(default=False),
) -> dict[str, Any]:
    _require_scope(x_api_key, "ontology.publish")
    try:
        from packages.pipelines.runner import create_run, dispatch_local

        run_id = create_run(
            "semantic_assist",
            {"domain": domain, "dry_run": dry_run},
            triggered_by="api",
        )
        dispatch_local(run_id)
        return {"status": "queued", "run_id": run_id, "pipeline_id": "semantic_assist"}
    except Exception as exc:  # noqa: BLE001
        # Fall back to in-process when pipeline runner unavailable.
        from packages.eakg.semantic.assist import run_semantic_assist

        report = await run_semantic_assist({"domain": domain, "dry_run": dry_run})
        return report


@router.post("/domains/{domain}/competency-questions")
async def post_competency_question(
    domain: str,
    body: CompetencyAddRequest,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> dict[str, Any]:
    record = _require_scope(x_api_key, "ontology.review")
    author = _resolve_reviewer(body.author, record)
    from packages.eakg.semantic.competency import add_competency_question

    try:
        return add_competency_question(
            domain,
            question=body.question,
            sparql=body.sparql,
            expected=body.expected,
            author=author,
            key_terms=body.key_terms,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/domains/{domain}/competency-questions/evaluate")
async def get_competency_evaluate(
    domain: str,
    version: str | None = Query(default=None),
) -> dict[str, Any]:
    from packages.eakg.semantic.competency import evaluate_competency_questions

    return await evaluate_competency_questions(domain, version=version)


@router.post("/discover")
async def post_discover(
    body: DiscoverRequest,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> dict[str, Any]:
    _require_scope(x_api_key, "ontology.publish")
    if body.layer not in LAYERS:
        raise HTTPException(status_code=400, detail=f"unknown layer: {body.layer}")
    from packages.eakg.semantic.discover import pipeline_id_for_layer

    pipeline_id = pipeline_id_for_layer(body.layer)
    if pipeline_id is None:
        raise HTTPException(status_code=400, detail=f"unknown layer: {body.layer}")
    try:
        from packages.pipelines.runner import create_run, dispatch_local

        params: dict[str, Any] = {
            "domain": body.domain,
            "dry_run": body.dry_run,
            "max_sections": body.max_sections,
        }
        run_id = create_run(
            pipeline_id,
            params,
            triggered_by=body.triggered_by,
        )
        dispatch_local(run_id)
        return {"status": "queued", "run_id": run_id, "pipeline_id": pipeline_id}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)[:300]) from exc


@router.get("/domains/{domain}/structured-index")
async def get_structured_index_summary(domain: str) -> dict[str, Any]:
    """Read-only summary of ``semantic.structured_index.{domain}`` (no symbol dump)."""
    from packages.eakg.artifact_store import get_eakg_artifact_store

    arts = get_eakg_artifact_store()
    arts.ensure_schema()
    raw = arts.get_kv(f"semantic.structured_index.{domain}")
    if not isinstance(raw, dict):
        return {
            "domain": domain,
            "present": False,
            "repositories": [],
            "symbol_count": 0,
            "enum_count": 0,
            "built_at": None,
            "content_hash": None,
        }
    symbols_raw = raw.get("symbols")
    enums_raw = raw.get("enums")
    repos_raw = raw.get("repositories")
    symbols: list[Any] = symbols_raw if isinstance(symbols_raw, list) else []
    enums: list[Any] = enums_raw if isinstance(enums_raw, list) else []
    repos: list[Any] = repos_raw if isinstance(repos_raw, list) else []
    return {
        "domain": domain,
        "present": True,
        "repositories": [str(r) for r in repos],
        "symbol_count": len(symbols),
        "enum_count": len(enums),
        "built_at": raw.get("built_at"),
        "content_hash": raw.get("content_hash"),
    }


@router.post("/domains/{domain}/publish")
async def post_publish(
    domain: str,
    body: PublishRequest,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> dict[str, Any]:
    record = _require_scope(x_api_key, "ontology.publish")
    reviewer = _resolve_reviewer(body.reviewer, record)
    return review.publish(
        domain,
        reviewer=reviewer,
        strict_definitions=body.strict_definitions,
    )


@router.post("/domains/{domain}/rollback")
async def post_rollback(
    domain: str,
    body: RollbackRequest,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> dict[str, Any]:
    record = _require_scope(x_api_key, "ontology.publish")
    reviewer = _resolve_reviewer(body.reviewer, record)
    return review.rollback(domain, body.version, reviewer=reviewer)


@router.post("/keys")
async def register_ontology_key(body: RegisterKeyRequest) -> dict[str, Any]:
    raw, record = _API_KEYS.register(body.label, body.scopes)
    return {
        "api_key": raw,
        "key_id": record.key_id,
        "scopes": record.scopes,
        "created_at": record.created_at,
    }
