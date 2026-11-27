"""SOP knowledge graph status routes (ADR-036)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from packages.eakg.artifact_store import get_eakg_artifact_store
from packages.eakg.semantic.release import active_version

router = APIRouter(prefix="/kg", tags=["kg"])


@router.get("/status")
async def kg_status(domain: str = Query(default="escrow")) -> dict[str, Any]:
    try:
        arts = get_eakg_artifact_store()
        arts.ensure_schema()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=503, detail=str(exc)[:200]) from exc
    versions = arts.get_kv("kg.page_versions") or {}
    join = arts.get_kv("docs.section_concepts") or {}
    pages = versions if isinstance(versions, dict) else {}
    sections = join.get("sections") if isinstance(join, dict) else {}
    if not isinstance(sections, dict):
        sections = {}
    facts = sum(int(v.get("facts") or 0) for v in pages.values() if isinstance(v, dict))
    return {
        "domain": domain,
        "ontology_version": active_version(arts, domain),
        "pages": len(pages),
        "facts": facts,
        "sections_tagged": len(sections),
        "page_versions": pages,
    }


@router.get("/pages/{page_id}")
async def kg_page(page_id: str, domain: str = Query(default="escrow")) -> dict[str, Any]:
    try:
        arts = get_eakg_artifact_store()
        arts.ensure_schema()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=503, detail=str(exc)[:200]) from exc
    versions = arts.get_kv("kg.page_versions") or {}
    meta = versions.get(page_id) if isinstance(versions, dict) else None
    join = arts.get_kv("docs.section_concepts") or {}
    sections = join.get("sections") if isinstance(join, dict) else {}
    if not isinstance(sections, dict):
        sections = join if isinstance(join, dict) else {}
    page_sections = {
        k: v for k, v in sections.items() if str(k).startswith(f"{page_id}#")
    }
    manifest = arts.get_kv("docs.crawl_manifest") or {}
    pages = manifest.get("pages") if isinstance(manifest, dict) else {}
    entry = pages.get(page_id) if isinstance(pages, dict) else None
    return {
        "domain": domain,
        "page_id": page_id,
        "manifest": entry,
        "extraction": meta,
        "section_concepts": page_sections,
    }


@router.get("/graph")
async def kg_graph(
    domain: str = Query(default="escrow"),
    version: str | None = Query(default=None),
    focus: str | None = Query(default=None),
    depth: int = Query(default=2, ge=0, le=8),
) -> dict[str, Any]:
    try:
        from packages.eakg.semantic.graph_view import build_graph_view

        return build_graph_view(
            domain, version=version, focus=focus, depth=depth
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=503, detail=str(exc)[:200]) from exc
