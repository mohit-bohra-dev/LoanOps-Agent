"""Taxonomy heading-hierarchy signal."""

from __future__ import annotations

from pathlib import Path

import pytest
from packages.eakg.artifact_store import FileEakgArtifactStore
from packages.eakg.ontology_review import decide
from packages.eakg.semantic.release import rebuild
from packages.eakg.semantic.state import semantic_repository_id, signature
from packages.eakg.semantic.taxonomy import run_taxonomy_discovery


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


def _approve_term(store: FileEakgArtifactStore, label: str) -> None:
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
async def test_heading_hierarchy_edge(file_store: FileEakgArtifactStore) -> None:
    _approve_term(file_store, "Escrow Management")
    _approve_term(file_store, "Shortage Handling")
    file_store.put_kv(
        "docs.crawl_manifest",
        {
            "pages": {
                "1": {
                    "path": "escrow/a.md",
                    "title": "Book",
                    "version": "1",
                    "space_key": "SC",
                }
            }
        },
    )
    file_store.put_sop_page(
        "escrow/a.md",
        "## Escrow Management\n\nIntro.\n\n### Shortage Handling\n\nDetails.\n",
    )
    report = await run_taxonomy_discovery({"domain": "escrow", "_arts": file_store})
    assert report["status"] == "ok"
    assert report["candidates_written"] >= 1
    props = file_store.read_proposals(semantic_repository_id("escrow", "taxonomy"))
    assert any("shortage handling" in str(p.get("label") or "").lower() for p in props)
