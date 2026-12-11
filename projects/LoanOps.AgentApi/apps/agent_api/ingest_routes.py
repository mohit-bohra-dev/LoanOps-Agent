"""Knowledge Ingestion Studio HTTP routes (``/ingest/*``).

Read routes are open; mutating routes enforce scopes via the shared
``ApiKeyStore`` helpers:
- ``ontology.review``: source CRUD, repository registration, batch create, proposal decide
- ``pipelines.run``: batch execution (``POST /ingest/batches/{id}/runs``)
- ``ontology.publish``: process approval, EAKG catalog publish
"""

from __future__ import annotations

from typing import Any

from apps.agent_api.api_keys_store import require_scope, resolve_actor
from fastapi import APIRouter, Header, HTTPException, Query
from packages.common.providers.factory import get_graph_store
from packages.common.settings import get_settings
from packages.eakg import process_graph
from packages.eakg import review as eakg_review
from packages.eakg.ingest.batches import (
    BatchValidationError,
    create_batch,
    get_batch,
    list_batches,
    start_batch,
    validate_and_store_batch,
)
from packages.eakg.ingest.diff import compute_batch_diff
from packages.eakg.ingest.review import list_batch_review
from packages.eakg.ingest.sources import (
    SourceCreatePayload,
    create_source,
    delete_source,
    list_sources,
    validate_source,
)
from packages.eakg.ingest.validate import supported_source_kinds
from packages.eakg.runtime import eakg_runtime
from packages.pipelines.runner import (
    PipelineBusyError,
    PipelineNotFoundError,
    create_run,
    dispatch_local,
    list_catalog,
)
from pydantic import BaseModel, Field

router = APIRouter(prefix="/ingest", tags=["ingest"])


class RegisterRepositoryBody(BaseModel):
    repository_id: str
    application: str
    git_url: str = ""
    application_id: str | None = None
    default_branch: str = "main"
    gitlab_project_id: int | None = None
    team: str = ""
    api_project_path: str = ""


class CreateBatchBody(BaseModel):
    domain: str = "escrow"
    source_ids: list[str]
    pipeline_ids: list[str]
    params: dict[str, Any] = Field(default_factory=dict)
    created_by: str = "anonymous"


class StartBatchRunsBody(BaseModel):
    triggered_by: str = "anonymous"


class ProposalDecideBody(BaseModel):
    decision: str
    reviewer: str = "anonymous"
    note: str = ""


class ProcessApproveBody(BaseModel):
    reviewer: str = "anonymous"


class PublishCatalogBody(BaseModel):
    reviewer: str = "anonymous"


def _catalog_specs_map(environment: str = "dev") -> dict[str, dict[str, Any]]:
    return {
        str(row["pipeline_id"]): row
        for row in list_catalog(environment=environment)
        if row.get("pipeline_id")
    }


@router.get("/sources")
async def get_ingest_sources() -> dict[str, Any]:
    _reg, _store, arts = eakg_runtime(get_settings())
    arts.ensure_schema()
    return {"sources": list_sources(arts)}


@router.post("/sources", status_code=201)
async def post_ingest_source(
    body: SourceCreatePayload,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> dict[str, Any]:
    record = require_scope(x_api_key, "ontology.review")
    created_by = resolve_actor(None, record)
    _reg, _store, arts = eakg_runtime(get_settings())
    try:
        src = create_source(arts, body.model_dump(), created_by=created_by)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"source": src}


@router.delete("/sources/{source_id}")
async def delete_ingest_source(
    source_id: str,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> dict[str, Any]:
    require_scope(x_api_key, "ontology.review")
    _reg, _store, arts = eakg_runtime(get_settings())
    arts.ensure_schema()
    if not delete_source(arts, source_id):
        raise HTTPException(status_code=404, detail=f"unknown source: {source_id}")
    return {"deleted": True, "source_id": source_id}


@router.post("/sources/{source_id}/validate")
async def post_validate_source(source_id: str) -> dict[str, Any]:
    cfg = get_settings()
    reg, _store, arts = eakg_runtime(cfg)
    arts.ensure_schema()
    try:
        updated = await validate_source(arts, source_id, registry=reg, settings=cfg)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"source": updated}


@router.get("/pipelines")
async def get_ingest_pipelines(
    environment: str = Query(default="dev"),
) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    for row in list_catalog(environment=environment):
        pid = str(row.get("pipeline_id") or "")
        rows.append(
            {
                **row,
                "supported_source_kinds": list(supported_source_kinds(pid)),
            }
        )
    return {"pipelines": rows, "environment": environment}


@router.get("/repositories")
async def get_ingest_repositories() -> dict[str, Any]:
    reg, _store, _arts = eakg_runtime(get_settings())
    return {"repositories": [r.to_dict() for r in reg.list()]}


@router.post("/repositories", status_code=201)
async def post_ingest_repository(
    body: RegisterRepositoryBody,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> dict[str, Any]:
    require_scope(x_api_key, "ontology.review")
    if not body.repository_id.strip() or not body.application.strip():
        raise HTTPException(status_code=422, detail="repository_id and application are required")
    reg, _store, _arts = eakg_runtime(get_settings())
    rec = reg.register(
        repository_id=body.repository_id.strip(),
        application=body.application.strip(),
        git_url=body.git_url.strip(),
        application_id=(body.application_id or body.repository_id).strip(),
        default_branch=body.default_branch.strip() or "main",
        gitlab_project_id=body.gitlab_project_id,
        team=body.team.strip(),
        api_project_path=body.api_project_path.strip(),
    )
    return {"repository": rec.to_dict()}


@router.post("/batches", status_code=201)
async def post_ingest_batch(
    body: CreateBatchBody,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> dict[str, Any]:
    record = require_scope(x_api_key, "ontology.review")
    created_by = resolve_actor(body.created_by, record)
    _reg, _store, arts = eakg_runtime(get_settings())
    try:
        batch = create_batch(
            arts,
            domain=body.domain,
            source_ids=body.source_ids,
            pipeline_ids=body.pipeline_ids,
            params=body.params,
            created_by=created_by,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"batch": batch}


@router.post("/batches/{batch_id}/validate")
async def post_validate_batch(batch_id: str) -> dict[str, Any]:
    _reg, _store, arts = eakg_runtime(get_settings())
    arts.ensure_schema()
    try:
        report = validate_and_store_batch(
            arts,
            batch_id,
            pipeline_specs=_catalog_specs_map(),
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return report


@router.post("/batches/{batch_id}/runs", status_code=202)
async def post_start_batch_runs(
    batch_id: str,
    body: StartBatchRunsBody | None = None,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> dict[str, Any]:
    record = require_scope(x_api_key, "pipelines.run")
    triggered_by = resolve_actor(body.triggered_by if body else None, record)
    _reg, _store, arts = eakg_runtime(get_settings())
    arts.ensure_schema()
    try:
        batch = start_batch(
            arts,
            batch_id,
            create_run_fn=create_run,
            dispatch_fn=dispatch_local,
            triggered_by=triggered_by,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PipelineNotFoundError as exc:
        raise HTTPException(status_code=404, detail=f"unknown pipeline: {exc}") from exc
    except (BatchValidationError, PipelineBusyError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"batch": batch, "run_ids": batch.get("run_ids", [])}


@router.get("/batches")
async def get_ingest_batches(
    domain: str | None = Query(default=None),
    status: str | None = Query(default=None),
) -> dict[str, Any]:
    _reg, _store, arts = eakg_runtime(get_settings())
    arts.ensure_schema()
    return {"batches": list_batches(arts, domain=domain, status=status)}


@router.get("/batches/{batch_id}")
async def get_ingest_batch_detail(batch_id: str) -> dict[str, Any]:
    _reg, _store, arts = eakg_runtime(get_settings())
    arts.ensure_schema()
    batch = get_batch(arts, batch_id)
    if batch is None:
        raise HTTPException(status_code=404, detail=f"unknown batch: {batch_id}")
    return {"batch": batch}


@router.get("/batches/{batch_id}/review")
async def get_ingest_batch_review(
    batch_id: str,
    family: str | None = Query(default=None),
) -> dict[str, Any]:
    cfg = get_settings()
    _reg, _store, arts = eakg_runtime(cfg)
    arts.ensure_schema()
    try:
        items = await list_batch_review(
            arts,
            batch_id,
            graph_store=get_graph_store(),
            settings=cfg,
            family=family,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"batch_id": batch_id, "items": items}


@router.post("/proposals/{proposal_id}/decide")
async def post_decide_proposal(
    proposal_id: str,
    body: ProposalDecideBody,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> dict[str, Any]:
    record = require_scope(x_api_key, "ontology.review")
    reviewer = resolve_actor(body.reviewer, record)
    decision_norm = body.decision.strip().lower()
    if decision_norm == "approve":
        decision_norm = "approved"
    elif decision_norm == "reject":
        decision_norm = "rejected"
    if decision_norm not in {"approved", "rejected"}:
        raise HTTPException(status_code=422, detail="decision must be approved|rejected")

    reg, store, arts = eakg_runtime(get_settings())
    arts.ensure_schema()
    repo_ids = [r.repository_id for r in reg.list()]
    found = any(
        str(p.get("proposal_id") or "") == proposal_id
        for rid in repo_ids
        for p in arts.read_proposals(rid)
    )
    if not found and store.proposals_root.is_dir():
        for p_file in store.proposals_root.glob("*.jsonl"):
            for line in p_file.read_text(encoding="utf-8").splitlines():
                if proposal_id in line:
                    found = True
                    break
            if found:
                break
    if not found:
        raise HTTPException(status_code=404, detail=f"unknown proposal: {proposal_id}")

    result = eakg_review.decide(
        store,
        proposal_id=proposal_id,
        decision=decision_norm,
        reviewer=reviewer,
        note=body.note,
    )
    return {"status": "ok", "decision": result}


@router.post("/processes/{process_id}/approve")
async def post_approve_process(
    process_id: str,
    body: ProcessApproveBody | None = None,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> dict[str, Any]:
    record = require_scope(x_api_key, "ontology.publish")
    reviewer = resolve_actor(body.reviewer if body else None, record)
    cfg = get_settings()
    gs = get_graph_store()
    result = await process_graph.set_review_status(
        gs,
        process_id,
        "approved",
        reviewer=reviewer,
        namespace=cfg.capability_kg.namespace,
    )
    return {"status": "ok", **result}


@router.post("/publish/eakg-catalog")
async def post_publish_eakg_catalog(
    body: PublishCatalogBody | None = None,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> dict[str, Any]:
    record = require_scope(x_api_key, "ontology.publish")
    reviewer = resolve_actor(body.reviewer if body else None, record)
    cfg = get_settings()
    _reg, store, arts = eakg_runtime(cfg)
    arts.ensure_schema()
    triples = eakg_review.publish_approved_catalog(
        store,
        namespace=cfg.capability_kg.namespace,
    )
    return {"status": "ok", "triples": triples, "reviewer": reviewer}


@router.get("/batches/{batch_id}/diff")
async def get_ingest_batch_diff(batch_id: str) -> dict[str, Any]:
    cfg = get_settings()
    _reg, _store, arts = eakg_runtime(cfg)
    arts.ensure_schema()
    try:
        return await compute_batch_diff(
            arts,
            batch_id,
            graph_store=get_graph_store(),
            settings=cfg,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
