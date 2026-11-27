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


def _seed_page(file_store: FileEakgArtifactStore) -> None:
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


class _RecordingStore:
    def __init__(self) -> None:
        self.writes: list[str] = []

    async def replace_named_graph(self, graph_iri: str, turtle: str) -> None:
        self.writes.append(graph_iri)


@pytest.mark.asyncio
async def test_conforming_graph_written(
    file_store: FileEakgArtifactStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _RecordingStore()
    monkeypatch.setattr(
        "packages.common.providers.factory.get_graph_store", lambda: fake
    )
    _seed_page(file_store)
    _approve(file_store, "vocabulary", "concept", "Escrow Analysis")
    _approve(file_store, "vocabulary", "concept", "Shortage")
    pub = publish("escrow", reviewer="bob", arts=file_store)
    assert pub["status"] == "ok"

    report = await run_sop_to_knowledge_graph(
        {
            "domain": "escrow",
            "mode": "full",
            "write_graph": True,
            "force": True,
            "_arts": file_store,
        }
    )
    assert report["status"] == "ok"
    assert report["quarantined"] == 0
    assert report["graph_errors"] == 0
    assert report["graph_written"] is True
    assert any("sop_kg:escrow:1" in k for k in fake.writes)


@pytest.mark.asyncio
async def test_missing_definition_quarantines(
    file_store: FileEakgArtifactStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _RecordingStore()
    monkeypatch.setattr(
        "packages.common.providers.factory.get_graph_store", lambda: fake
    )
    _seed_page(file_store)
    _approve(file_store, "vocabulary", "concept", "Escrow Analysis", definition="")
    _approve(file_store, "vocabulary", "concept", "Shortage", definition="")
    pub = publish("escrow", reviewer="bob", arts=file_store)
    assert pub["status"] == "ok"

    report = await run_sop_to_knowledge_graph(
        {
            "domain": "escrow",
            "mode": "full",
            "write_graph": True,
            "force": True,
            "_arts": file_store,
        }
    )
    assert report["quarantined"] >= 1
    assert report["graph_written"] is False
    q = file_store.get_kv("semantic.kg_quarantine.escrow.1")
    assert isinstance(q, dict)
    assert "report" in q
    assert fake.writes == []


@pytest.mark.asyncio
async def test_graph_store_error_counted(
    file_store: FileEakgArtifactStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    class BoomStore:
        async def replace_named_graph(self, *_a: object, **_k: object) -> None:
            raise RuntimeError("graph down")

    monkeypatch.setattr(
        "packages.common.providers.factory.get_graph_store", lambda: BoomStore()
    )
    _seed_page(file_store)
    _approve(file_store, "vocabulary", "concept", "Escrow Analysis")
    _approve(file_store, "vocabulary", "concept", "Shortage")
    publish("escrow", reviewer="bob", arts=file_store)

    report = await run_sop_to_knowledge_graph(
        {
            "domain": "escrow",
            "mode": "full",
            "write_graph": True,
            "force": True,
            "_arts": file_store,
        }
    )
    assert report["graph_errors"] == 1
    assert report["graph_written"] is False
