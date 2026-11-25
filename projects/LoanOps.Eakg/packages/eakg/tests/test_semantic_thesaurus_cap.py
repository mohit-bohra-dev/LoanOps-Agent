"""Thesaurus closeMatch cap + link-graph related edges."""

from __future__ import annotations

from pathlib import Path

import pytest
from packages.eakg.artifact_store import FileEakgArtifactStore
from packages.eakg.ontology_review import decide
from packages.eakg.semantic.release import rebuild
from packages.eakg.semantic.state import semantic_repository_id, signature
from packages.eakg.semantic.thesaurus import run_thesaurus_discovery


@pytest.fixture
def file_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FileEakgArtifactStore:
    root = tmp_path / "store"
    reg = tmp_path / "repositories.yaml"
    reg.write_text("repositories: []\n", encoding="utf-8")
    store = FileEakgArtifactStore(root, registry_path=reg)
    store.ensure_schema()
    monkeypatch.setenv("EAKG_STORE__BACKEND", "file")
    monkeypatch.setenv("EAKG_STORE__FILE_SHARD_DIR", str(root))
    monkeypatch.setenv("EAKG__REGISTRY_PATH", str(reg))
    from packages.common.settings import get_settings

    get_settings.cache_clear()
    return store


def _approve(store: FileEakgArtifactStore, label: str) -> None:
    sig = signature("escrow", "concept", label, layer="vocabulary")
    store.append_proposal(
        semantic_repository_id("escrow", "vocabulary"),
        {
            "candidate_id": sig,
            "domain": "escrow",
            "layer": "vocabulary",
            "kind": "concept",
            "label": label,
            "pref_label": label,
            "normalized_label": label.lower(),
            "signature": sig,
            "status": "proposed",
            "source": "structural",
            "proposed_by": "alice",
            "definition": f"{label} def",
            "evidence": [{"page_id": "1", "quote": label}],
            "created_at": "t",
            "updated_at": "t",
        },
    )
    st = rebuild(store, "escrow", layer="vocabulary")[sig]
    decide(
        sig,
        "approve",
        reviewer="bob",
        expected_revision=st.revision,
        domain="escrow",
        arts=store,
    )


@pytest.mark.asyncio
async def test_close_match_capped_and_embedding_source(
    file_store: FileEakgArtifactStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    for lab in ("Alpha", "Beta", "Gamma", "Delta", "Epsilon", "Zeta"):
        _approve(file_store, lab)

    class _Emb:
        async def embed(self, text: str) -> object:
            # Nearly identical vectors → all pairs above threshold.
            return type("R", (), {"vector": [1.0, 0.01, 0.0]})()

    monkeypatch.setattr(
        "packages.eakg.semantic.thesaurus.get_embedding_provider", lambda: _Emb()
    )
    file_store.put_kv("docs.crawl_manifest", {"pages": {}})
    report = await run_thesaurus_discovery(
        {
            "domain": "escrow",
            "similarity_threshold": 0.5,
            "max_close_matches_per_term": 2,
            "_arts": file_store,
        }
    )
    assert report["status"] == "ok"
    props = file_store.read_proposals(semantic_repository_id("escrow", "thesaurus"))
    closes = [p for p in props if p.get("kind") == "close_match"]
    # 6 terms × top-2 undirected-deduped → at most ~6 pairs, not C(6,2)=15.
    assert len(closes) <= 6
    assert all(p.get("source") == "embedding" for p in closes)
    assert all(
        p.get("confidence") is not None for p in closes
    )  # scored as embedding, not llm


@pytest.mark.asyncio
async def test_link_graph_related(
    file_store: FileEakgArtifactStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    _approve(file_store, "Escrow Analysis")
    _approve(file_store, "Shortage")
    file_store.put_kv(
        "docs.crawl_manifest",
        {
            "pages": {
                "10": {"title": "Escrow Analysis", "path": "a.md", "version": "1"},
                "20": {"title": "Shortage", "path": "b.md", "version": "1"},
            }
        },
    )
    file_store.put_kv(
        "docs.doc_links",
        {"edges": [{"from": "10#root", "to": "20#root"}]},
    )

    class _NoEmb:
        async def embed(self, text: str) -> object:
            raise RuntimeError("no emb")

    monkeypatch.setattr(
        "packages.eakg.semantic.thesaurus.get_embedding_provider", lambda: _NoEmb()
    )
    report = await run_thesaurus_discovery({"domain": "escrow", "_arts": file_store})
    assert report["status"] == "ok"
    props = file_store.read_proposals(semantic_repository_id("escrow", "thesaurus"))
    related = [p for p in props if p.get("kind") == "related"]
    assert related
    assert related[0].get("source") == "structural"
