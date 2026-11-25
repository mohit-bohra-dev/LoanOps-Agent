"""KG relation facts + facts_written counting (ADR-036 amendment)."""

from __future__ import annotations

from pathlib import Path

import pytest
from packages.eakg.artifact_store import FileEakgArtifactStore
from packages.eakg.ontology_review import decide, publish
from packages.eakg.semantic.kg_extract import run_sop_to_knowledge_graph
from packages.eakg.semantic.state import semantic_repository_id, signature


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


def _approve(store: FileEakgArtifactStore, layer: str, kind: str, label: str, **extra: object) -> None:
    from packages.eakg.semantic.release import rebuild

    sig = signature("escrow", kind, label, layer=layer)
    row = {
        "candidate_id": sig,
        "domain": "escrow",
        "layer": layer,
        "kind": kind,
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
        **extra,
    }
    store.append_proposal(semantic_repository_id("escrow", layer), row)
    st = rebuild(store, "escrow", layer=layer)[sig]
    decide(
        sig,
        "approve",
        reviewer="bob",
        expected_revision=st.revision,
        domain="escrow",
        arts=store,
    )


@pytest.mark.asyncio
async def test_facts_counted_without_graph_write(file_store: FileEakgArtifactStore) -> None:
    file_store.put_kv(
        "docs.crawl_manifest",
        {
            "pages": {
                "1": {
                    "path": "escrow/a.md",
                    "title": "Escrow Analysis",
                    "version": "1",
                    "space_key": "SC",
                    "source_url": "https://example.test/1",
                }
            }
        },
    )
    file_store.put_sop_page(
        "escrow/a.md",
        "# Escrow Analysis\n\n"
        "Escrow Analysis applies Shortage when balance is low.\n",
    )
    _approve(file_store, "vocabulary", "concept", "Escrow Analysis")
    _approve(file_store, "vocabulary", "concept", "Shortage")
    _approve(
        file_store,
        "ontology",
        "object_property",
        "applies",
        relation={"domain": "escrow analysis", "range": "shortage", "predicate": "applies"},
        alt_labels=["applies"],
    )
    pub = publish("escrow", reviewer="bob", arts=file_store)
    assert pub["status"] == "ok"

    report = await run_sop_to_knowledge_graph(
        {
            "domain": "escrow",
            "mode": "full",
            "write_graph": False,
            "force": True,
            "_arts": file_store,
        }
    )
    assert report["status"] == "ok"
    assert report["facts_written"] > 0
    assert report["graph_written"] is False
    assert report["sections_tagged"] >= 1
