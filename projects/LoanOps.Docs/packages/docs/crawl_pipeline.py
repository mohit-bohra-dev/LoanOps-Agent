"""Confluence spaces crawl pipeline (ADR-033 docs fan-out).

Fetches whole Confluence spaces (live) or re-scans the offline SOP page
cache (local/file mode), persists page bodies via the EAKG artifact store,
and writes a crawl manifest + raw section links consumed by the downstream
``sop_to_link_graph`` and ``sop_to_doc_embeddings`` pipelines.

Params:
    dry_run (bool): estimate counts without writing anything. Default False.
    space_keys (list[str] | None): override ``DATA__CONFLUENCE__SPACE_KEYS``.
    _heartbeat (Callable[[], None] | None): wired by the pipeline runner
        (``runner.execute_run``); this entrypoint calls it periodically
        during long crawls. Never persisted to the run ledger.
"""

from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path
from typing import Any

from packages.common.settings import get_settings
from packages.eakg.artifact_store import content_hash_payload, get_eakg_artifact_store

logger = logging.getLogger(__name__)

_HEARTBEAT_EVERY = 10


def _call_heartbeat(heartbeat: Any, count: int) -> None:
    """Call the runner-supplied heartbeat every ``_HEARTBEAT_EVERY`` pages."""
    if heartbeat is None or not callable(heartbeat):
        return
    if count % _HEARTBEAT_EVERY != 0:
        return
    try:
        heartbeat()
    except Exception:  # noqa: BLE001
        logger.warning("crawl heartbeat callback failed", exc_info=True)


def _section_keys(sections_json: str | None) -> list[str]:
    if not sections_json:
        return []
    try:
        sections = json.loads(sections_json)
    except Exception:  # noqa: BLE001
        return []
    if not isinstance(sections, list):
        return []
    return [
        str(s.get("section_key"))
        for s in sections
        if isinstance(s, dict) and s.get("section_key")
    ]


def _parse_local_frontmatter(text: str) -> dict[str, str]:
    """Minimal ``key: value`` front-matter parser for cached crawl artifacts."""
    if not text.startswith("---"):
        return {}
    parts = text.split("---", 2)
    if len(parts) < 3:
        return {}
    out: dict[str, str] = {}
    for line in parts[1].splitlines():
        if ":" not in line:
            continue
        key, _, val = line.partition(":")
        out[key.strip()] = val.strip().strip('"').strip("'")
    return out


async def _crawl_live(
    *,
    space_keys: list[str],
    old_pages: dict[str, Any],
    heartbeat: Any,
) -> tuple[dict[str, Any], list[dict[str, Any]], int, int]:
    """Fetch every page in ``space_keys`` via the live Confluence REST API."""
    from packages.common.providers.policy_source import ConfluencePolicyProvider

    cfg = get_settings()
    crawl_cfg = cfg.data.confluence.model_copy(
        update={"space_keys": space_keys, "page_ids": [], "ancestor_ids": []}
    )
    provider = ConfluencePolicyProvider(crawl_cfg)
    pages = await provider.fetch_pages()

    new_pages: dict[str, Any] = {}
    raw_links: list[dict[str, Any]] = []
    fetched = 0
    skipped = 0

    for i, page in enumerate(pages, start=1):
        page_id = str(
            page.metadata.get("page_id") or page.metadata.get("confluence_page_id") or ""
        )
        if not page_id:
            continue
        rel_path = str(page.metadata.get("source") or page.source or "")
        if not rel_path.endswith(".md"):
            rel_path = f"{rel_path}.md"
        version = str(page.metadata.get("version") or "")
        old_entry = old_pages.get(page_id)
        unchanged = bool(old_entry and version and str(old_entry.get("version")) == version)
        if unchanged:
            skipped += 1
        else:
            fetched += 1

        new_pages[page_id] = {
            "path": rel_path,
            "space_key": page.metadata.get("space_key", ""),
            "title": page.title,
            "version": version,
            "source_url": page.metadata.get("source_url", ""),
            "parent_id": page.metadata.get("parent_id", ""),
            "section_keys": _section_keys(page.metadata.get("sections_json")),
            "_body": page.content,
            "_unchanged": unchanged,
        }

        try:
            links = json.loads(page.metadata.get("raw_links_json") or "[]")
        except Exception:  # noqa: BLE001
            links = []
        if isinstance(links, list):
            for link in links:
                if isinstance(link, dict):
                    raw_links.append({**link, "from_page_id": page_id})

        _call_heartbeat(heartbeat, i)

    return new_pages, raw_links, fetched, skipped


async def _crawl_cache(
    *,
    cache_dir: Path,
    old_pages: dict[str, Any],
    heartbeat: Any,
) -> tuple[dict[str, Any], list[dict[str, Any]], int, int]:
    """Re-scan cached Confluence markdown artifacts (offline / file-mode)."""
    md_files = sorted(cache_dir.rglob("*.md"))
    new_pages: dict[str, Any] = {}
    fetched = 0
    skipped = 0

    for i, path in enumerate(md_files, start=1):
        text = path.read_text(encoding="utf-8")
        fm = _parse_local_frontmatter(text)
        body = text.split("---", 2)[-1].strip() if text.startswith("---") else text
        rel = path.relative_to(cache_dir).as_posix()
        page_id = fm.get("confluence_page_id") or rel
        content_hash = hashlib.sha256(body.encode("utf-8")).hexdigest()

        old_entry = old_pages.get(page_id)
        unchanged = bool(old_entry and old_entry.get("content_hash") == content_hash)
        if unchanged:
            skipped += 1
        else:
            fetched += 1

        new_pages[page_id] = {
            "path": rel,
            "space_key": fm.get("space_key", ""),
            "title": fm.get("title", rel),
            "version": fm.get("version", ""),
            "source_url": fm.get("source_url", ""),
            "parent_id": fm.get("parent_id", ""),
            "section_keys": [],
            "content_hash": content_hash,
            "_body": body,
            "_unchanged": unchanged,
        }

        _call_heartbeat(heartbeat, i)

    # Local cache has no captured hyperlinks (no raw HTML) — link_pipeline
    # falls back to a deterministic markdown-link scan in this mode.
    return new_pages, [], fetched, skipped


async def run_crawl_confluence_spaces(params: dict[str, Any]) -> dict[str, Any]:
    """Crawl Confluence spaces, persisting the SOP cache + crawl manifest.

    Live mode (``DATA__SOP_CONFLUENCE_MODE=live`` + space keys configured)
    fetches every page in the target spaces via REST. Otherwise falls back
    to re-scanning the offline artifact cache
    (``DATA__CONFLUENCE__ARTIFACT_DIR``). Returns ``status="failed"`` with a
    clear error when neither source is available.
    """
    dry_run = bool(params.get("dry_run") or False)
    heartbeat = params.pop("_heartbeat", None)
    cfg = get_settings()
    confluence_cfg = cfg.data.confluence

    override_space_keys = params.get("space_keys")
    space_keys = (
        [str(s) for s in override_space_keys]
        if isinstance(override_space_keys, list) and override_space_keys
        else list(confluence_cfg.space_keys)
    )

    try:
        arts = get_eakg_artifact_store()
        arts.ensure_schema()
    except Exception as exc:  # noqa: BLE001
        return {
            "status": "failed",
            "error": f"artifact_store_unavailable:{str(exc)[:200]}",
            "dry_run": dry_run,
        }

    old_manifest = arts.get_kv("docs.crawl_manifest") or {}
    old_pages = (
        old_manifest.get("pages") if isinstance(old_manifest.get("pages"), dict) else {}
    )

    use_live = bool(
        space_keys
        and cfg.data.sop_confluence_mode == "live"
        and confluence_cfg.base_url
        and confluence_cfg.username
        and confluence_cfg.api_token
    )

    if use_live:
        try:
            new_pages, raw_links, fetched, skipped = await _crawl_live(
                space_keys=space_keys, old_pages=old_pages, heartbeat=heartbeat
            )
        except Exception as exc:  # noqa: BLE001
            logger.exception("crawl_confluence_spaces: live fetch failed")
            return {
                "status": "failed",
                "error": f"confluence_fetch_failed:{str(exc)[:200]}",
                "dry_run": dry_run,
            }
    else:
        cache_dir = Path(confluence_cfg.artifact_dir)
        has_cache = cache_dir.is_dir() and any(cache_dir.rglob("*.md"))
        if not has_cache and not old_pages:
            # Never crawled before and nothing cached — genuinely no source.
            return {
                "status": "failed",
                "error": (
                    "no_confluence_source: set DATA__SOP_CONFLUENCE_MODE=live with "
                    "DATA__CONFLUENCE__SPACE_KEYS (or pass a space_keys param), or "
                    f"populate the offline cache at {cache_dir}"
                ),
                "dry_run": dry_run,
            }
        if has_cache:
            new_pages, raw_links, fetched, skipped = await _crawl_cache(
                cache_dir=cache_dir, old_pages=old_pages, heartbeat=heartbeat
            )
        else:
            # Cache emptied since the last crawl — report everything removed.
            new_pages, raw_links, fetched, skipped = {}, [], 0, 0

    removed_ids = sorted(set(old_pages) - set(new_pages))

    # Hash the stable manifest shape only (exclude ephemeral page bodies /
    # per-run flags) so dry-run and real-run hashes match for the same crawl.
    stored_pages = {
        pid: {k: v for k, v in entry.items() if not k.startswith("_")}
        for pid, entry in new_pages.items()
    }
    crawl_hash = content_hash_payload(stored_pages)

    if dry_run:
        return {
            "status": "ok",
            "pages_fetched": fetched,
            "pages_skipped": skipped,
            "pages_removed": len(removed_ids),
            "dry_run": True,
            "crawl_hash": crawl_hash,
        }

    for entry in new_pages.values():
        if entry.get("_unchanged"):
            continue
        body = entry.get("_body")
        if isinstance(body, str):
            arts.put_sop_page(str(entry["path"]), body)

    arts.put_kv("docs.crawl_manifest", {"crawl_hash": crawl_hash, "pages": stored_pages})
    arts.put_kv("docs.raw_section_links", {"crawl_hash": crawl_hash, "links": raw_links})
    if removed_ids:
        arts.put_kv("docs.removed_pages", {"crawl_hash": crawl_hash, "removed": removed_ids})

    return {
        "status": "ok",
        "pages_fetched": fetched,
        "pages_skipped": skipped,
        "pages_removed": len(removed_ids),
        "dry_run": False,
        "crawl_hash": crawl_hash,
    }
