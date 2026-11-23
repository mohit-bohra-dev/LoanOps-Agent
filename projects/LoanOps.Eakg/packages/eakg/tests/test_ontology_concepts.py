"""ADR-035 Phase 3 — SOP → ontology concepts + concept embeddings (no network)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import patch

from packages.common.providers.testing import (
    MockEmbeddingProvider,
    MockVectorStoreProvider,
)
from packages.eakg.artifact_store import FileEakgArtifactStore
from packages.eakg.ontology_concepts import (
    ONTOLOGY_CONCEPTS_NAMESPACE,
    SECTION_CONCEPTS_KV,
    run_ontology_to_concept_embeddings,
    run_sop_to_ontology_concepts,
)


def _store(tmp_path: Path) -> FileEakgArtifactStore:
    store = FileEakgArtifactStore(tmp_path / "pipeline_store", registry_path=tmp_path / "r.yaml")
    store.ensure_schema()
    return store


def _seed_release(arts: FileEakgArtifactStore) -> None:
    """One approved concept 'Escrow Analysis' as the active escrow release."""
    arts.put_kv("ontology.active.escrow", {"domain": "escrow", "version": "0.1.0"})
    arts.put_kv(
        "ontology.release.escrow.0.1.0",
        {
            "domain": "escrow",
            "version": "0.1.0",
            "candidates": [
                {
                    "candidate_id": "c1",
                    "kind": "concept",
                    "label": "Escrow Analysis",
                    "status": "approved",
                    "definition": "A yearly review of the escrow account.",
                    "capability_ids": ["GetEscrowDetail"],
                }
            ],
        },
    )


def _seed_sop(arts: FileEakgArtifactStore) -> None:
    arts.put_sop_page(
        "escrow/analysis.md",
        "# Escrow Analysis\n\nEscrow Analysis is a yearly review of the account.\n",
    )
    arts.put_kv(
        "docs.crawl_manifest",
        {
            "crawl_hash": "abc",
            "pages": {
                "123": {
                    "path": "escrow/analysis.md",
                    "space_key": "ESCROW",
                    "title": "Escrow Analysis",
                }
            },
        },
    )


# --------------------------- matching -> section_concepts ------------------
def test_matching_writes_section_concepts(tmp_path: Path) -> None:
    arts = _store(tmp_path)
    _seed_release(arts)
    _seed_sop(arts)

    report = asyncio.run(
        run_sop_to_ontology_concepts(
            {"domain": "escrow", "_arts": arts, "write_graph": False}
        )
    )

    assert report["status"] == "ok"
    assert report["core_only"] is False
    assert report["sections_matched"] >= 1
    assert report["sections_quarantined"] == 0
    assert report["section_keys_written"] >= 1

    payload = arts.get_kv(SECTION_CONCEPTS_KV)
    assert payload is not None
    sections = payload["sections"]
    assert "123#escrow-analysis" in sections
    tags = sections["123#escrow-analysis"]
    assert tags == [
        {"concept_id": "c1", "confidence": 1.0, "capability_ids": ["GetEscrowDetail"]}
    ]


# --------------------------- SHACL fail -> quarantine ----------------------
def test_shacl_failure_quarantines_section(tmp_path: Path) -> None:
    arts = _store(tmp_path)
    _seed_release(arts)
    _seed_sop(arts)

    with patch(
        "packages.eakg.ontology_concepts.validate_graph",
        return_value=(False, "nonconforming"),
    ):
        report = asyncio.run(
            run_sop_to_ontology_concepts(
                {"domain": "escrow", "_arts": arts, "write_graph": False}
            )
        )

    assert report["status"] == "partial"
    assert report["sections_quarantined"] >= 1
    assert any(q["section_key"] == "123#escrow-analysis" for q in report["quarantined"])

    payload = arts.get_kv(SECTION_CONCEPTS_KV)
    assert payload is not None
    # Quarantined section is NOT written into the join table.
    assert "123#escrow-analysis" not in payload["sections"]


# --------------------------- core-only (no release) ------------------------
def test_core_only_mode_uses_headings(tmp_path: Path) -> None:
    arts = _store(tmp_path)
    _seed_sop(arts)  # no active release seeded

    report = asyncio.run(
        run_sop_to_ontology_concepts(
            {"domain": "escrow", "_arts": arts, "write_graph": False}
        )
    )

    assert report["status"] == "ok"
    assert report["core_only"] is True
    payload = arts.get_kv(SECTION_CONCEPTS_KV)
    assert payload is not None
    assert "123#escrow-analysis" in payload["sections"]


# --------------------------- missing manifest -> failed --------------------
def test_missing_manifest_fails(tmp_path: Path) -> None:
    arts = _store(tmp_path)
    _seed_release(arts)
    report = asyncio.run(
        run_sop_to_ontology_concepts({"domain": "escrow", "_arts": arts})
    )
    assert report["status"] == "failed"


# --------------------------- concept embeddings ----------------------------
def test_concept_embeddings_upserts_namespace(tmp_path: Path) -> None:
    arts = _store(tmp_path)
    _seed_release(arts)
    store = MockVectorStoreProvider()

    report = asyncio.run(
        run_ontology_to_concept_embeddings(
            {
                "domain": "escrow",
                "_arts": arts,
                "_embedding": MockEmbeddingProvider(),
                "_vector_store": store,
            }
        )
    )

    assert report["status"] == "ok"
    assert report["concepts_embedded"] == 1
    assert report["namespace"] == ONTOLOGY_CONCEPTS_NAMESPACE
    assert "c1" in store._store[ONTOLOGY_CONCEPTS_NAMESPACE]
