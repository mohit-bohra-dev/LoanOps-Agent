"""``sop_to_link_graph`` pipeline — raw section hyperlinks → ``docs.doc_links``.

ADR-035 Phase 1. Reads ``docs.raw_section_links`` (hyperlinks extracted per
section by ``crawl_confluence_spaces``, ``packages.common.html_sections.
SectionLink`` shape plus a ``from_page_id`` provenance field) and
``docs.crawl_manifest`` (``page_id -> {section_keys, version, path, ...}``)
from the EAKG artifact KV store, resolves them into a section-key link graph
via :func:`packages.docs.link_graph.build_section_link_graph`, and persists
the result at ``docs.doc_links`` for ``search_docs`` (query-time join) and
``sop_to_graphrag`` (community edges) to consume.
"""

from __future__ import annotations

from typing import Any

from packages.docs.link_graph import build_section_link_graph

RAW_LINKS_KEY = "docs.raw_section_links"
CRAWL_MANIFEST_KEY = "docs.crawl_manifest"
DOC_LINKS_KEY = "docs.doc_links"


def _load_raw_links(payload: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not payload:
        return []
    links = payload.get("links")
    return [link for link in links if isinstance(link, dict)] if isinstance(links, list) else []


def _load_pages(payload: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    if not payload:
        return {}
    pages = payload.get("pages")
    if not isinstance(pages, dict):
        return {}
    return {str(k): v for k, v in pages.items() if isinstance(v, dict)}


async def run_sop_to_link_graph(params: dict[str, Any]) -> dict[str, Any]:
    """Pipeline entrypoint: build and persist the section link graph.

    Returns ``{status: "ok", edge_count, crawl_hash}`` on success, or
    ``{status: "partial", error: "raw_links_missing", ...}`` when
    ``docs.raw_section_links`` has not been populated yet (e.g.
    ``crawl_confluence_spaces`` has not run).
    """
    params = dict(params or {})
    params.pop("_heartbeat", None)
    max_hub_ratio = float(params.get("max_hub_ratio") or 0.25)

    try:
        from packages.eakg.artifact_store import get_eakg_artifact_store

        arts = get_eakg_artifact_store()
        raw_payload = arts.get_kv(RAW_LINKS_KEY)
        manifest_payload = arts.get_kv(CRAWL_MANIFEST_KEY)
    except Exception as exc:  # noqa: BLE001 — artifact store optional in some envs
        return {
            "status": "partial",
            "error": "artifact_store_unavailable",
            "detail": str(exc)[:300],
        }

    raw_links = _load_raw_links(raw_payload)
    pages = _load_pages(manifest_payload)

    if not raw_links:
        return {
            "status": "partial",
            "error": "raw_links_missing",
            "hint": (
                f"Run crawl_confluence_spaces (writes {RAW_LINKS_KEY} + "
                f"{CRAWL_MANIFEST_KEY}) before sop_to_link_graph"
            ),
        }

    graph_payload = build_section_link_graph(
        raw_links,
        pages=pages,
        max_hub_ratio=max_hub_ratio,
    )

    try:
        arts.put_kv(DOC_LINKS_KEY, graph_payload)
    except Exception as exc:  # noqa: BLE001
        return {
            "status": "partial",
            "error": "put_kv_failed",
            "detail": str(exc)[:300],
        }

    return {
        "status": "ok",
        "edge_count": len(graph_payload.get("edges") or []),
        "crawl_hash": graph_payload.get("crawl_hash"),
    }
