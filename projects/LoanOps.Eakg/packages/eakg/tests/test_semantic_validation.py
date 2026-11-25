"""Validation matrix + publish gate tests."""

from __future__ import annotations

from pathlib import Path

import pytest
from packages.eakg.artifact_store import FileEakgArtifactStore
from packages.eakg.ontology_review import decide, publish
from packages.eakg.semantic.state import semantic_repository_id, signature
from packages.eakg.semantic.validation import build_validation_matrix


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


def _approve_vocab(store: FileEakgArtifactStore, label: str = "Shortage") -> None:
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
            "definition": f"{label} definition",
            "evidence": [{"page_id": "1", "quote": label}],
            "created_at": "t",
            "updated_at": "t",
        },
    )
    from packages.eakg.semantic.release import rebuild

    st = rebuild(store, "escrow", layer="vocabulary")[sig]
    decide(
        sig,
        "approve",
        reviewer="bob",
        expected_revision=st.revision,
        domain="escrow",
        arts=store,
    )


def test_matrix_pass_and_publish(file_store: FileEakgArtifactStore) -> None:
    _approve_vocab(file_store)
    matrix = build_validation_matrix("escrow", arts=file_store)
    assert "rows" in matrix
    cycle_row = next(r for r in matrix["rows"] if r["check"] == "taxonomy_cycles")
    assert cycle_row["status"] == "pass"
    result = publish("escrow", reviewer="bob", arts=file_store)
    assert result["status"] == "ok"


def test_cycles_block_publish(file_store: FileEakgArtifactStore) -> None:
    _approve_vocab(file_store, "Alpha")
    _approve_vocab(file_store, "Beta")
    # A broader B and B broader A → cycle
    for subj, obj in (("alpha", "beta"), ("beta", "alpha")):
        label = f"{subj} broader {obj}"
        sig = signature("escrow", "broader", label, layer="taxonomy")
        file_store.append_proposal(
            semantic_repository_id("escrow", "taxonomy"),
            {
                "candidate_id": sig,
                "domain": "escrow",
                "layer": "taxonomy",
                "kind": "broader",
                "label": label,
                "pref_label": label,
                "normalized_label": label,
                "signature": sig,
                "status": "proposed",
                "source": "structural",
                "proposed_by": "alice",
                "relation": {
                    "subject_id": subj,
                    "predicate": "broader",
                    "object_id": obj,
                },
                "evidence": [{"page_id": "1", "quote": label}],
                "created_at": "t",
                "updated_at": "t",
            },
        )
        from packages.eakg.semantic.release import rebuild

        st = rebuild(file_store, "escrow", layer="taxonomy")[sig]
        decide(
            sig,
            "approve",
            reviewer="bob",
            expected_revision=st.revision,
            domain="escrow",
            arts=file_store,
        )

    matrix = build_validation_matrix("escrow", arts=file_store)
    cycle_row = next(r for r in matrix["rows"] if r["check"] == "taxonomy_cycles")
    assert cycle_row["status"] == "fail"
    assert cycle_row["blocking"] is True
    result = publish("escrow", reviewer="bob", arts=file_store)
    assert result["status"] == "blocked"
    assert result.get("error") == "validation_failed"
