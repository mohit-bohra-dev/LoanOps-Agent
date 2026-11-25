"""Crawl pipeline — cache-mode dry_run / real-run / no-source behavior."""

from __future__ import annotations

from pathlib import Path

import pytest
from packages.docs.crawl_pipeline import run_crawl_confluence_spaces
from packages.eakg.artifact_store import FileEakgArtifactStore

_PAGE_MD = (
    "---\n"
    "id: confluence-123\n"
    "category: escrow\n"
    "state: national\n"
    'version: "3"\n'
    "title: Escrow Overview\n"
    "source_url: https://example.atlassian.net/wiki/spaces/SC/pages/123/Escrow\n"
    "confluence_page_id: 123\n"
    "---\n\n"
    "# Escrow Overview\n\nShortage handling rules.\n"
)


@pytest.fixture
def file_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FileEakgArtifactStore:
    root = tmp_path / "pipeline_store"
    reg = tmp_path / "repositories.yaml"
    reg.write_text("repositories: []\n", encoding="utf-8")
    store = FileEakgArtifactStore(root, registry_path=reg)
    store.ensure_schema()

    monkeypatch.setenv("EAKG_STORE__BACKEND", "file")
    monkeypatch.setenv("EAKG_STORE__FILE_SHARD_DIR", str(root))
    monkeypatch.setenv("EAKG__REGISTRY_PATH", str(reg))
    monkeypatch.setenv("EAKG__WORKSPACE_DIR", str(tmp_path / "workspace"))
    from packages.common.settings import get_settings

    get_settings.cache_clear()
    return store


def _set_cache_dir(monkeypatch: pytest.MonkeyPatch, cache_dir: Path) -> None:
    monkeypatch.setenv("DATA__CONFLUENCE__ARTIFACT_DIR", str(cache_dir))
    monkeypatch.setenv("DATA__SOP_CONFLUENCE_MODE", "cache")
    from packages.common.settings import get_settings

    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_crawl_dry_run_cache_mode_counts_without_writing(
    tmp_path: Path, file_store: FileEakgArtifactStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache_dir = tmp_path / "confluence_cache"
    cache_dir.mkdir()
    (cache_dir / "escrow-overview.md").write_text(_PAGE_MD, encoding="utf-8")
    _set_cache_dir(monkeypatch, cache_dir)

    report = await run_crawl_confluence_spaces({"dry_run": True})

    assert report["status"] == "ok"
    assert report["dry_run"] is True
    assert report["pages_fetched"] == 1
    assert report["pages_skipped"] == 0
    assert report["pages_removed"] == 0
    assert report["crawl_hash"]
    # Dry run must not write anything to the artifact store.
    assert file_store.get_kv("docs.crawl_manifest") is None
    assert file_store.get_sop_page("escrow-overview.md") is None


@pytest.mark.asyncio
async def test_crawl_real_run_writes_manifest_then_skips_unchanged(
    tmp_path: Path, file_store: FileEakgArtifactStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache_dir = tmp_path / "confluence_cache"
    cache_dir.mkdir()
    (cache_dir / "escrow-overview.md").write_text(_PAGE_MD, encoding="utf-8")
    _set_cache_dir(monkeypatch, cache_dir)

    report = await run_crawl_confluence_spaces({"dry_run": False})

    assert report["status"] == "ok"
    assert report["dry_run"] is False
    assert report["pages_fetched"] == 1

    manifest = file_store.get_kv("docs.crawl_manifest")
    assert manifest is not None
    assert manifest["crawl_hash"] == report["crawl_hash"]
    assert "123" in manifest["pages"]
    assert manifest["pages"]["123"]["path"] == "escrow-overview.md"
    assert file_store.get_sop_page("escrow-overview.md") is not None

    # Second run, same content: skipped (version/hash unchanged).
    report2 = await run_crawl_confluence_spaces({"dry_run": False})
    assert report2["pages_skipped"] == 1
    assert report2["pages_fetched"] == 0
    assert report2["pages_removed"] == 0


@pytest.mark.asyncio
async def test_crawl_detects_removed_pages(
    tmp_path: Path, file_store: FileEakgArtifactStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache_dir = tmp_path / "confluence_cache"
    cache_dir.mkdir()
    page_path = cache_dir / "escrow-overview.md"
    page_path.write_text(_PAGE_MD, encoding="utf-8")
    _set_cache_dir(monkeypatch, cache_dir)

    first = await run_crawl_confluence_spaces({"dry_run": False})
    assert first["pages_removed"] == 0

    page_path.unlink()
    second = await run_crawl_confluence_spaces({"dry_run": False})
    assert second["pages_removed"] == 1
    removed = file_store.get_kv("docs.removed_pages")
    assert removed is not None
    assert "123" in removed["removed"]


@pytest.mark.asyncio
async def test_crawl_no_source_fails_clearly(
    tmp_path: Path, file_store: FileEakgArtifactStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    empty_dir = tmp_path / "no_cache_here"
    _set_cache_dir(monkeypatch, empty_dir)

    report = await run_crawl_confluence_spaces({"dry_run": True})

    assert report["status"] == "failed"
    assert "no_confluence_source" in report["error"]


@pytest.mark.asyncio
async def test_crawl_page_ids_merges_scoped_without_removing_others(
    tmp_path: Path, file_store: FileEakgArtifactStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Single-page live crawl must merge, not wipe the rest of the manifest."""
    cache_dir = tmp_path / "confluence_cache"
    cache_dir.mkdir()
    _set_cache_dir(monkeypatch, cache_dir)
    monkeypatch.setenv("DATA__SOP_CONFLUENCE_MODE", "cache")
    monkeypatch.setenv("DATA__CONFLUENCE__BASE_URL", "https://example.atlassian.net")
    monkeypatch.setenv("DATA__CONFLUENCE__USERNAME", "u")
    monkeypatch.setenv("DATA__CONFLUENCE__API_TOKEN", "t")
    from packages.common.settings import get_settings

    get_settings.cache_clear()

    file_store.put_kv(
        "docs.crawl_manifest",
        {
            "crawl_hash": "old",
            "pages": {
                "111": {"path": "a.md", "version": "1", "section_keys": []},
                "222": {"path": "b.md", "version": "1", "section_keys": []},
            },
        },
    )
    file_store.put_kv(
        "docs.raw_section_links",
        {
            "crawl_hash": "old",
            "links": [
                {"from_page_id": "111", "from_section_key": "111#root", "to_page_id": "222"},
                {"from_page_id": "222", "from_section_key": "222#root", "to_page_id": "111"},
            ],
        },
    )

    async def _fake_live(**kwargs: object) -> tuple[dict, list, int, int]:
        return (
            {
                "222": {
                    "path": "confluence/escrow/updated.md",
                    "space_key": "SC",
                    "title": "Updated",
                    "version": "9",
                    "source_url": "https://example/wiki",
                    "parent_id": "",
                    "section_keys": ["222#root"],
                    "_body": "# Updated\n",
                    "_unchanged": False,
                }
            },
            [
                {
                    "from_page_id": "222",
                    "from_section_key": "222#root",
                    "to_page_id": "999",
                    "anchor_text": "x",
                }
            ],
            1,
            0,
        )

    monkeypatch.setattr(
        "packages.docs.crawl_pipeline._crawl_live",
        _fake_live,
    )

    report = await run_crawl_confluence_spaces(
        {"dry_run": False, "page_ids": ["222"], "space_keys": [], "ancestor_ids": []}
    )

    assert report["status"] == "ok"
    assert report["scoped"] is True
    assert report["pages_removed"] == 0
    assert report["pages_fetched"] == 1

    manifest = file_store.get_kv("docs.crawl_manifest")
    assert manifest is not None
    assert set(manifest["pages"]) == {"111", "222"}
    assert manifest["pages"]["222"]["version"] == "9"
    assert manifest["pages"]["111"]["path"] == "a.md"

    raw = file_store.get_kv("docs.raw_section_links")
    assert raw is not None
    links = raw["links"]
    assert any(link.get("from_page_id") == "111" for link in links)
    assert any(link.get("to_page_id") == "999" for link in links)
    # Old edges from page 222 replaced by the new batch.
    assert sum(1 for link in links if link.get("from_page_id") == "222") == 1


@pytest.mark.asyncio
async def test_crawl_ancestor_ids_only_ignores_env_page_ids(
    tmp_path: Path, file_store: FileEakgArtifactStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Explicit ancestor_ids must not inherit DATA__CONFLUENCE__PAGE_IDS."""
    cache_dir = tmp_path / "confluence_cache"
    cache_dir.mkdir()
    _set_cache_dir(monkeypatch, cache_dir)
    monkeypatch.setenv("DATA__SOP_CONFLUENCE_MODE", "cache")
    monkeypatch.setenv("DATA__CONFLUENCE__BASE_URL", "https://example.atlassian.net")
    monkeypatch.setenv("DATA__CONFLUENCE__USERNAME", "u")
    monkeypatch.setenv("DATA__CONFLUENCE__API_TOKEN", "t")
    monkeypatch.setenv("DATA__CONFLUENCE__PAGE_IDS", '["999","888"]')
    monkeypatch.setenv("DATA__CONFLUENCE__SPACE_KEYS", '["SC"]')
    from packages.common.settings import get_settings

    get_settings.cache_clear()

    captured: dict[str, object] = {}

    async def _fake_live(**kwargs: object) -> tuple[dict, list, int, int]:
        captured.update(kwargs)
        return (
            {
                "417": {
                    "path": "confluence/escrow/leaf.md",
                    "space_key": "SC",
                    "title": "Leaf",
                    "version": "1",
                    "source_url": "https://example/wiki",
                    "parent_id": "188",
                    "section_keys": ["417#root"],
                    "_body": "# Leaf\n",
                    "_unchanged": False,
                }
            },
            [],
            1,
            0,
        )

    monkeypatch.setattr("packages.docs.crawl_pipeline._crawl_live", _fake_live)

    report = await run_crawl_confluence_spaces(
        {"dry_run": False, "ancestor_ids": ["1887175360"]}
    )

    assert report["status"] == "ok"
    assert report["scoped"] is True
    assert captured.get("page_ids") == []
    assert captured.get("space_keys") == []
    assert captured.get("ancestor_ids") == ["1887175360"]
    assert report.get("ancestor_ids") == ["1887175360"]
    assert report.get("page_ids") == []


@pytest.mark.asyncio
async def test_crawl_calls_heartbeat_periodically(
    tmp_path: Path, file_store: FileEakgArtifactStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache_dir = tmp_path / "confluence_cache"
    cache_dir.mkdir()
    for i in range(1, 12):
        (cache_dir / f"page-{i}.md").write_text(
            f"---\nconfluence_page_id: {i}\nversion: \"1\"\ntitle: Page {i}\n---\n\n# Page {i}\n",
            encoding="utf-8",
        )
    _set_cache_dir(monkeypatch, cache_dir)

    calls: list[int] = []

    def _heartbeat() -> None:
        calls.append(1)

    await run_crawl_confluence_spaces({"dry_run": False, "_heartbeat": _heartbeat})

    # 11 pages, heartbeat fires every 10th page -> exactly 1 call.
    assert len(calls) == 1
