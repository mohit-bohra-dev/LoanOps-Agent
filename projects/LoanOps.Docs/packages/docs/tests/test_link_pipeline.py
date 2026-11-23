"""``sop_to_link_graph`` pipeline entrypoint — KV wiring around ``build_section_link_graph``.

Unit coverage for ``build_section_link_graph`` itself lives in
``test_link_graph.py``; this file covers the pipeline entrypoint's artifact
KV read/write contract (``docs.raw_section_links`` + ``docs.crawl_manifest``
in, ``docs.doc_links`` out) that ``crawl_confluence_spaces`` feeds.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from packages.docs.link_pipeline import run_sop_to_link_graph
from packages.eakg.artifact_store import FileEakgArtifactStore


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


@pytest.mark.asyncio
async def test_link_graph_builds_and_persists_section_edges(
    file_store: FileEakgArtifactStore,
) -> None:
    """Crawl-shaped KV in (as written by ``crawl_confluence_spaces``) ->
    ``docs.doc_links`` section-key edges out."""
    file_store.put_kv(
        "docs.crawl_manifest",
        {
            "crawl_hash": "hash1",
            "pages": {
                "100": {
                    "path": "escrow/overview.md",
                    "version": "1",
                    "section_keys": ["100#root"],
                },
                "200": {
                    "path": "escrow/details.md",
                    "version": "1",
                    "section_keys": ["200#root", "200#fees"],
                },
            },
        },
    )
    file_store.put_kv(
        "docs.raw_section_links",
        {
            "crawl_hash": "hash1",
            "links": [
                {
                    "from_section_key": "100#root",
                    "to_page_id": "200",
                    "to_anchor": "fees",
                    "anchor_text": "fee details",
                    "evidence_snippet": "see fee details",
                    "from_page_id": "100",
                }
            ],
        },
    )

    # max_hub_ratio=1.0: this fixture only has 2 crawled pages, where the
    # default 0.25 ratio would flag "200" as a hub off a single inbound
    # link (same small-crawl edge case covered in test_link_graph.py).
    report = await run_sop_to_link_graph({"max_hub_ratio": 1.0})

    assert report["status"] == "ok"
    assert report["edge_count"] == 1
    stored = file_store.get_kv("docs.doc_links")
    assert stored is not None
    assert stored["version"] == 2
    assert stored["edges"][0]["from"] == "100#root"
    assert stored["edges"][0]["to"] == "200#fees"
    assert stored["edges"][0]["kind"] == "hyperlink"


@pytest.mark.asyncio
async def test_link_graph_partial_when_no_raw_links_yet(
    file_store: FileEakgArtifactStore,
) -> None:
    """Before any crawl has run (no ``docs.raw_section_links``), the
    pipeline reports ``partial`` with a clear hint rather than crashing."""
    report = await run_sop_to_link_graph({})

    assert report["status"] == "partial"
    assert report["error"] == "raw_links_missing"
    assert file_store.get_kv("docs.doc_links") is None


@pytest.mark.asyncio
async def test_link_graph_strips_heartbeat_param(
    file_store: FileEakgArtifactStore,
) -> None:
    """``_heartbeat`` (wired by the runner) must never reach artifact KV
    lookups or crash the entrypoint — it is popped immediately."""
    calls: list[int] = []
    report = await run_sop_to_link_graph({"_heartbeat": lambda: calls.append(1)})
    # No raw links configured — still returns a well-formed report, proving
    # the callable param did not blow up anything upstream of that check.
    assert report["status"] == "partial"
    assert calls == []
