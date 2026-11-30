"""FastAPI routes for the LLM-Free Vocabulary Extraction Platform (/vocab/*)."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

from apps.agent_api.api_keys_store import get_api_key_store
from fastapi import APIRouter, Header, HTTPException, Query
from fastapi.responses import Response
from packages.vocab.bridge import promote_run_candidates
from packages.vocab.config_schema import RunRequestConfig
from packages.vocab.eval_metrics import Grade
from packages.vocab.evaluation import EvaluationService
from packages.vocab.models import SuggestedLayer
from packages.vocab.orchestrator import ExtractionOrchestrator
from pydantic import BaseModel, Field

router = APIRouter(prefix="/vocab", tags=["vocab"])

_ORCHESTRATOR = ExtractionOrchestrator()
_API_KEYS = get_api_key_store()


def _require_promote_scope(x_api_key: str | None) -> Any:
    if not x_api_key:
        raise HTTPException(status_code=401, detail="X-API-Key required")
    record = _API_KEYS.verify(x_api_key)
    if record is None:
        raise HTTPException(status_code=401, detail="Invalid API key")
    if "ontology.publish" not in record.scopes and "ontology.review" not in record.scopes:
        raise HTTPException(
            status_code=403, detail="missing scope: ontology.publish or ontology.review"
        )
    return record


class PresetCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    description: str = ""
    selected_extractors: list[str] = Field(min_length=1)
    common_config: dict[str, Any] = Field(default_factory=dict)
    extractor_configs: dict[str, dict[str, Any]] = Field(default_factory=dict)


class PromoteRequest(BaseModel):
    domain: str | None = None
    candidate_ids: list[str] | None = None


class EvalBenchmarkRequest(BaseModel):
    domain: str = "escrow"
    gold_grades: dict[str, Grade] = Field(default_factory=dict)
    inline_texts: list[dict[str, str]] = Field(default_factory=list)
    source_types: list[str] = Field(default_factory=lambda: ["sop_page", "confluence_page"])


@router.get("/extractors")
async def list_extractors() -> dict[str, Any]:
    """List registered deterministic extractors, capabilities, health, and config schemas."""
    items = [m.model_dump() for m in _ORCHESTRATOR.registry.list_metadata()]
    return {"extractors": items}


@router.get("/sources")
async def list_sources() -> dict[str, Any]:
    """List available SOP collections, Confluence spaces, and supported source types."""
    return await asyncio.to_thread(_ORCHESTRATOR.ingest_svc.list_available_sources)


@router.get("/presets")
async def list_presets() -> dict[str, Any]:
    """List saved extractor + parameter presets."""
    presets = await asyncio.to_thread(_ORCHESTRATOR.store.list_presets)
    return {"presets": [p.model_dump() for p in presets]}


@router.post("/presets")
async def create_preset(body: PresetCreateRequest) -> dict[str, Any]:
    """Save a versioned extractor + parameter preset."""
    preset = await asyncio.to_thread(
        _ORCHESTRATOR.save_preset,
        name=body.name,
        description=body.description,
        selected_extractors=body.selected_extractors,
        common_config=dict(body.common_config),
        extractor_configs=dict(body.extractor_configs),
    )
    return {"preset": preset.model_dump()}


@router.post("/runs/validate")
async def validate_run(body: RunRequestConfig) -> dict[str, Any]:
    """Dry-run config/dependency validation, warnings, and workload estimate."""
    report = await asyncio.to_thread(_ORCHESTRATOR.validate, body)
    return report.model_dump()


@router.post("/runs")
async def start_run(body: RunRequestConfig) -> dict[str, Any]:
    """Execute a deterministic vocabulary extraction run (thread-offloaded)."""
    obs_trace_id = str(uuid.uuid4())
    run, candidates = await asyncio.to_thread(
        _ORCHESTRATOR.execute_run, body, obs_trace_id=obs_trace_id
    )
    return {
        "run": run.model_dump(),
        "candidate_count": len(candidates),
        "obs_trace_id": obs_trace_id,
    }


@router.get("/runs")
async def list_runs(
    domain: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
) -> dict[str, Any]:
    """List extraction runs ordered by newest first."""
    runs = await asyncio.to_thread(_ORCHESTRATOR.store.list_runs, domain=domain, limit=limit)
    return {"runs": [r.model_dump() for r in runs]}


@router.get("/runs/compare")
async def compare_runs(
    base: str = Query(...),
    target: str = Query(...),
) -> dict[str, Any]:
    """Compare two runs: Jaccard overlap, added/removed terms, yield & score shifts."""
    try:
        return await asyncio.to_thread(_ORCHESTRATOR.compare_runs, base, target)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/runs/{run_id}")
async def get_run(run_id: str) -> dict[str, Any]:
    """Get run lifecycle state and per-extractor progress/summaries."""
    run = await asyncio.to_thread(_ORCHESTRATOR.store.get_run, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run not found: {run_id}")
    return {"run": run.model_dump()}


@router.post("/runs/{run_id}/cancel")
async def cancel_run(run_id: str) -> dict[str, Any]:
    """Request cooperative cancellation of an active extraction run."""
    ok = await asyncio.to_thread(_ORCHESTRATOR.cancel_run, run_id)
    if not ok:
        raise HTTPException(status_code=404, detail=f"Active run not found: {run_id}")
    return {"status": "cancel_requested", "run_id": run_id}


@router.get("/runs/{run_id}/candidates")
async def get_run_candidates(
    run_id: str,
    extractor: str | None = Query(default=None),
    kind: str | None = Query(default=None),
    suggested_layer: SuggestedLayer | None = Query(default=None),
    min_score: float = Query(default=0.0),
    search: str | None = Query(default=None),
    sort: str = Query(default="score_desc"),
) -> dict[str, Any]:
    """Filter and sort run candidates with full verbatim evidence provenance."""
    run = await asyncio.to_thread(_ORCHESTRATOR.store.get_run, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run not found: {run_id}")
    cands = await asyncio.to_thread(_ORCHESTRATOR.store.load_run_candidates, run_id)
    filtered = []
    q = (search or "").strip().lower()
    for c in cands:
        if extractor and extractor not in c.extractors:
            continue
        if kind and c.kind != kind:
            continue
        if suggested_layer and c.triage.suggested_layer != suggested_layer:
            continue
        if c.composite_score < min_score:
            continue
        if q and q not in c.pref_label.lower() and q not in c.normalized_label.lower():
            continue
        filtered.append(c)

    if sort == "label_asc":
        filtered.sort(key=lambda c: c.pref_label.lower())
    elif sort == "evidence_desc":
        filtered.sort(key=lambda c: (-len(c.evidence), -c.composite_score))
    else:
        filtered.sort(key=lambda c: (-c.composite_score, c.pref_label.lower()))

    return {
        "run_id": run_id,
        "total": len(filtered),
        "candidates": [c.model_dump() for c in filtered],
    }


@router.get("/runs/{run_id}/export")
async def export_run(
    run_id: str,
    format: str = Query(default="json", pattern="^(json|csv|skos_ttl)$"),
) -> Response:
    """Export run candidates as JSON, CSV, or SKOS Turtle."""
    run = await asyncio.to_thread(_ORCHESTRATOR.store.get_run, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run not found: {run_id}")
    body, media_type = await asyncio.to_thread(_ORCHESTRATOR.export_candidates, run_id, fmt=format)
    return Response(content=body, media_type=media_type)


@router.post("/runs/{run_id}/promote")
async def promote_run(
    run_id: str,
    body: PromoteRequest,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> dict[str, Any]:
    """Push selected candidates as `proposed` to `semantic:vocabulary:{domain}`."""
    record = _require_promote_scope(x_api_key)
    actor_id = getattr(record, "key_id", None) or getattr(record, "name", None) or getattr(record, "id", None)
    obs_trace_id = str(uuid.uuid4())
    try:
        return await asyncio.to_thread(
            promote_run_candidates,
            run_id=run_id,
            domain=body.domain,
            candidate_ids=body.candidate_ids,
            store=_ORCHESTRATOR.store,
            obs=_ORCHESTRATOR.obs,
            obs_trace_id=obs_trace_id,
            actor_id=str(actor_id) if actor_id else None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/eval/benchmark")
async def run_eval_benchmark(body: EvalBenchmarkRequest) -> dict[str, Any]:
    """Run 5-way deterministic extractor benchmark against golden dataset."""
    svc = EvaluationService(_ORCHESTRATOR)
    return await asyncio.to_thread(
        svc.run_five_way_benchmark,
        domain=body.domain,
        gold_grades=body.gold_grades,
        inline_texts=body.inline_texts,
        source_types=body.source_types,
    )
