"""Docs ingest CLI writes via DocsService only."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from packages.common.providers.embedding import EmbeddingResult
from packages.common.providers.vector_store import VectorDocument
from packages.docs.ingest import _page_unchanged, ingest_sops, run_sop_to_doc_embeddings


class _Emb:
    async def embed(self, text: str) -> EmbeddingResult:
        return EmbeddingResult(vector=[0.1, 0.2], dimensions=2, model="test")

    async def embed_batch(self, texts: list[str]) -> list[EmbeddingResult]:
        return [await self.embed(t) for t in texts]

    async def get_dimensions(self) -> int:
        return 2


class _Store:
    def __init__(self) -> None:
        self.docs: list[VectorDocument] = []
        self.deleted: list[str] = []

    async def create_collection(self, namespace: str, vector_size: int) -> None:
        return None

    async def upsert(
        self, documents: list[VectorDocument], *, namespace: str
    ) -> None:
        self.docs.extend(documents)

    async def search(self, *args: Any, **kwargs: Any) -> list[Any]:
        return []

    async def delete(self, ids: list[str], *, namespace: str) -> None:
        self.deleted.extend(ids)


def test_page_unchanged_version_and_hash() -> None:
    assert _page_unchanged(
        {"version": "2", "content_hash": "aaa"},
        {"version": "2", "content_hash": "bbb"},
    )
    assert _page_unchanged(
        {"version": "", "content_hash": "aaa"},
        {"version": "", "content_hash": "aaa"},
    )
    assert not _page_unchanged(
        {"version": "1", "content_hash": "aaa"},
        {"version": "2", "content_hash": "aaa"},
    )
    # legacy manifest row (no content_hash, no matching version) → re-embed
    assert not _page_unchanged(
        {"version": "", "crawl_hash": "global"},
        {"version": "", "content_hash": "aaa", "crawl_hash": "global"},
    )
    assert not _page_unchanged(None, {"version": "1"})


@pytest.mark.asyncio
async def test_ingest_sops_indexes_markdown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "escrow.md").write_text("# Escrow\n\nShortage rules.\n", encoding="utf-8")
    store = _Store()
    monkeypatch.setattr(
        "packages.docs.ingest.get_embedding_provider", lambda: _Emb()
    )
    monkeypatch.setattr(
        "packages.docs.ingest.get_vector_store_provider", lambda: store
    )
    count = await ingest_sops(tmp_path)
    assert count >= 1
    assert store.docs
    assert all((d.metadata or {}).get("corpus") == "sop" for d in store.docs)


@pytest.mark.asyncio
async def test_incremental_reembeds_only_changed_page(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from packages.eakg.artifact_store import FileEakgArtifactStore

    root = tmp_path / "store"
    reg = tmp_path / "repositories.yaml"
    reg.write_text("repositories: []\n", encoding="utf-8")
    arts = FileEakgArtifactStore(root, registry_path=reg)
    arts.ensure_schema()
    arts.put_sop_page("a.md", "# A\n\nunchanged\n")
    arts.put_sop_page("b.md", "# B\n\nedited\n")
    arts.put_sop_page("c.md", "# C\n\nalso unchanged\n")
    arts.put_kv(
        "docs.crawl_manifest",
        {
            "crawl_hash": "run2",
            "pages": {
                "1": {
                    "path": "a.md",
                    "version": "1",
                    "content_hash": "ha",
                    "title": "A",
                },
                "2": {
                    "path": "b.md",
                    "version": "2",
                    "content_hash": "hb2",
                    "title": "B",
                },
                "3": {
                    "path": "c.md",
                    "version": "",
                    "content_hash": "hc",
                    "title": "C",
                },
            },
        },
    )
    arts.put_kv(
        "docs.embed_manifest",
        {
            "1": {"version": "1", "content_hash": "ha", "chunk_ids": ["c1"], "crawl_hash": "run1"},
            "2": {"version": "1", "content_hash": "hb1", "chunk_ids": ["c2"], "crawl_hash": "run1"},
            "3": {"version": "", "content_hash": "hc", "chunk_ids": ["c3"], "crawl_hash": "run1"},
            # legacy page that will appear in next crawl without content_hash match
        },
    )
    store = _Store()
    monkeypatch.setattr(
        "packages.docs.ingest.get_embedding_provider", lambda: _Emb()
    )
    monkeypatch.setattr(
        "packages.docs.ingest.get_vector_store_provider", lambda: store
    )
    monkeypatch.setattr(
        "packages.eakg.artifact_store.get_eakg_artifact_store", lambda: arts
    )
    report = await run_sop_to_doc_embeddings({})
    assert report["status"] == "ok"
    assert report["pages_skipped"] == 2  # 1 and 3 unchanged
    assert report["pages_indexed"] == 1  # only page 2
    emb = arts.get_kv("docs.embed_manifest")
    assert emb["2"]["version"] == "2"
    assert emb["2"]["content_hash"] == "hb2"
    assert emb["1"]["chunk_ids"] == ["c1"]


@pytest.mark.asyncio
async def test_legacy_manifest_row_reembeds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from packages.eakg.artifact_store import FileEakgArtifactStore

    root = tmp_path / "store"
    reg = tmp_path / "repositories.yaml"
    reg.write_text("repositories: []\n", encoding="utf-8")
    arts = FileEakgArtifactStore(root, registry_path=reg)
    arts.ensure_schema()
    arts.put_sop_page("a.md", "# A\n\nbody\n")
    arts.put_kv(
        "docs.crawl_manifest",
        {
            "crawl_hash": "new",
            "pages": {
                "1": {"path": "a.md", "version": "", "content_hash": "ha", "title": "A"},
            },
        },
    )
    arts.put_kv(
        "docs.embed_manifest",
        {"1": {"version": "", "chunk_ids": ["old"], "crawl_hash": "old"}},
    )
    store = _Store()
    monkeypatch.setattr(
        "packages.docs.ingest.get_embedding_provider", lambda: _Emb()
    )
    monkeypatch.setattr(
        "packages.docs.ingest.get_vector_store_provider", lambda: store
    )
    monkeypatch.setattr(
        "packages.eakg.artifact_store.get_eakg_artifact_store", lambda: arts
    )
    report = await run_sop_to_doc_embeddings({})
    assert report["pages_indexed"] == 1
    assert report["pages_skipped"] == 0
    emb = arts.get_kv("docs.embed_manifest")
    assert emb["1"]["content_hash"] == "ha"
