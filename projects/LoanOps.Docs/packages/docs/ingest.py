"""CLI: index SOP markdown into docs vector namespace (pgvector).

Product: live Confluence via policy provider (``DATA__SOP_CONFLUENCE_MODE=live``).
File/offline: directory arg or ``Postgres/sop_page_cache``.

Usage:
  uv run python -m packages.docs.ingest
  uv run python -m packages.docs.ingest path/to/markdown
"""

from __future__ import annotations

import argparse
import asyncio
import logging
from pathlib import Path
from typing import Any

from packages.common.providers.factory import (
    get_embedding_provider,
    get_policy_source_provider,
    get_vector_store_provider,
)
from packages.common.settings import get_settings
from packages.docs.service import DocsService

logger = logging.getLogger(__name__)


async def ingest_sops(sops_dir: str | Path) -> int:
    """Index ``*.md`` under ``sops_dir`` into the ``docs`` vector namespace."""
    root = Path(sops_dir)
    if not root.is_dir():
        raise FileNotFoundError(f"SOP directory not found: {root}")
    svc = DocsService(get_embedding_provider(), get_vector_store_provider())
    await svc.ensure_collection()
    count = await svc.index_directory(root, corpus="sop")
    logger.info("Indexed %s chunks from %s (namespace=docs).", count, root)
    return count


async def ingest_from_policy_provider() -> int:
    """Fetch SOPs via configured policy source and embed into pgvector ``docs``."""
    pages = await get_policy_source_provider().fetch_pages()
    svc = DocsService(get_embedding_provider(), get_vector_store_provider())
    await svc.ensure_collection()
    try:
        from packages.eakg.artifact_store import get_eakg_artifact_store

        arts = get_eakg_artifact_store()
    except Exception:  # noqa: BLE001
        arts = None

    total = 0
    for page in pages:
        rel = str(page.metadata.get("source") or page.source or page.title)
        if not rel.endswith(".md"):
            rel = f"{rel}.md" if "/" in rel else f"confluence/{rel}.md"
        rel_path = (
            rel.replace("confluence/", "", 1) if rel.startswith("confluence/") else rel
        )
        if arts is not None:
            arts.put_sop_page(rel_path, page.content)
        chunk_ids = await svc.index_markdown_text(
            page.content,
            rel_path=rel_path,
            corpus="sop",
            extra_metadata={
                "title": page.title,
                **{k: v for k, v in page.metadata.items() if isinstance(v, str)},
            },
        )
        total += len(chunk_ids)
    logger.info("Indexed %s chunks from %s policy page(s).", total, len(pages))
    return total


async def ingest_default() -> int:
    """Product live Confluence when configured; else file-mode SOP cache."""
    cfg = get_settings()
    if cfg.data.sop_confluence_mode == "live" or cfg.data.sop_source in (
        "confluence",
        "both",
    ):
        if cfg.data.sop_confluence_mode == "live" or cfg.data.sop_source != "local":
            return await ingest_from_policy_provider()
    cache = Path(cfg.data.confluence.artifact_dir)
    if cache.is_dir():
        return await ingest_sops(cache)
    raise FileNotFoundError(
        "No SOP corpus: set DATA__SOP_CONFLUENCE_MODE=live or pass a markdown directory"
    )


def _page_unchanged(old: dict[str, Any] | None, entry: dict[str, Any]) -> bool:
    """Per-page skip: version match when both set, else content_hash. Never global crawl_hash."""
    if old is None:
        return False
    version = str(entry.get("version") or "")
    old_version = str(old.get("version") or "")
    if version and old_version:
        return version == old_version
    content_hash = str(entry.get("content_hash") or "")
    old_hash = str(old.get("content_hash") or "")
    if content_hash and old_hash:
        return content_hash == old_hash
    return False


async def run_sop_to_doc_embeddings(params: dict[str, Any]) -> dict[str, Any]:
    """Incremental SOP → embeddings sync driven by ``docs.crawl_manifest``.

    Re-embeds only pages whose ``version`` or ``content_hash`` changed since
    the last run (tracked in ``docs.embed_manifest``). ``crawl_hash`` is kept
    for freshness reporting only. Deletes vector chunks for pages the latest
    crawl removed. Falls back to full ingest when no crawl manifest exists.
    """
    heartbeat = params.pop("_heartbeat", None)
    from packages.eakg.artifact_store import get_eakg_artifact_store

    try:
        arts = get_eakg_artifact_store()
        arts.ensure_schema()
    except Exception as exc:  # noqa: BLE001
        return {"status": "failed", "error": f"artifact_store_unavailable:{str(exc)[:200]}"}

    manifest_raw = arts.get_kv("docs.crawl_manifest")
    manifest: dict[str, Any] = manifest_raw if isinstance(manifest_raw, dict) else {}
    pages = manifest.get("pages")
    if not isinstance(pages, dict) or not pages:
        try:
            n = await ingest_default()
        except FileNotFoundError as exc:
            return {"status": "failed", "error": str(exc)[:300]}
        return {"status": "ok", "chunks_indexed": n, "mode": "fallback_full_ingest"}

    crawl_hash = str(manifest.get("crawl_hash") or "")
    embed_manifest_raw = arts.get_kv("docs.embed_manifest")
    embed_manifest: dict[str, Any] = (
        embed_manifest_raw if isinstance(embed_manifest_raw, dict) else {}
    )

    svc = DocsService(get_embedding_provider(), get_vector_store_provider())
    await svc.ensure_collection()

    new_embed_manifest: dict[str, Any] = {}
    pages_indexed = 0
    pages_skipped = 0
    chunks_indexed = 0
    chunks_deleted = 0

    for page_id, entry in pages.items():
        if not isinstance(entry, dict):
            continue
        path = str(entry.get("path") or "")
        if not path:
            continue
        old = embed_manifest.get(page_id)
        old = old if isinstance(old, dict) else None
        version = str(entry.get("version") or "")
        content_hash = str(entry.get("content_hash") or "")
        if _page_unchanged(old, entry) and old is not None:
            new_embed_manifest[page_id] = old
            pages_skipped += 1
            continue

        body = arts.get_sop_page(path)
        if body is None:
            logger.warning("sop_to_doc_embeddings: missing cached body for %s", path)
            continue

        if old and old.get("chunk_ids"):
            try:
                await svc.delete_chunks(list(old["chunk_ids"]))
                chunks_deleted += len(old["chunk_ids"])
            except Exception:  # noqa: BLE001
                logger.warning("failed deleting stale chunks for page %s", page_id)

        chunk_ids = await svc.index_markdown_text(
            body,
            rel_path=path,
            corpus="sop",
            extra_metadata={
                "title": str(entry.get("title") or ""),
                "page_id": page_id,
                "source_url": str(entry.get("source_url") or ""),
                "space_key": str(entry.get("space_key") or ""),
            },
        )
        chunks_indexed += len(chunk_ids)
        pages_indexed += 1
        new_embed_manifest[page_id] = {
            "version": version,
            "content_hash": content_hash,
            "chunk_ids": chunk_ids,
            "crawl_hash": crawl_hash,  # freshness reporting only
        }
        if heartbeat is not None and callable(heartbeat) and pages_indexed % 10 == 0:
            try:
                heartbeat()
            except Exception:  # noqa: BLE001
                logger.warning("embed heartbeat callback failed", exc_info=True)

    removed_payload = arts.get_kv("docs.removed_pages")
    removed_ids = removed_payload.get("removed") if isinstance(removed_payload, dict) else None
    removed_ids = removed_ids if isinstance(removed_ids, list) else []
    # Belt-and-suspenders: also catch any embed_manifest entry whose page_id
    # no longer appears in the latest crawl manifest at all.
    stale_ids = set(embed_manifest) - set(pages)
    for page_id in {str(p) for p in removed_ids} | stale_ids:
        old = embed_manifest.get(page_id)
        if not isinstance(old, dict):
            continue
        chunk_ids = old.get("chunk_ids") or []
        if chunk_ids:
            try:
                await svc.delete_chunks(list(chunk_ids))
                chunks_deleted += len(chunk_ids)
            except Exception:  # noqa: BLE001
                logger.warning("failed deleting removed-page chunks for page %s", page_id)
        new_embed_manifest.pop(page_id, None)

    arts.put_kv("docs.embed_manifest", new_embed_manifest)

    return {
        "status": "ok",
        "pages_indexed": pages_indexed,
        "pages_skipped": pages_skipped,
        "chunks_indexed": chunks_indexed,
        "chunks_deleted": chunks_deleted,
        "crawl_hash": crawl_hash,
    }


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO)
    parser = argparse.ArgumentParser(
        description="Ingest SOP markdown into the docs vector namespace"
    )
    parser.add_argument(
        "sops_dir",
        nargs="?",
        default="",
        help="Optional directory of SOP markdown (default: policy provider / cache)",
    )
    args = parser.parse_args(argv)
    try:
        if args.sops_dir:
            asyncio.run(ingest_sops(args.sops_dir))
        else:
            asyncio.run(ingest_default())
    except Exception as e:
        logger.exception("Ingestion failed: %s", e)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
