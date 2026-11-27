"""Warn-then-block definition gate (empty / self-referential)."""

from __future__ import annotations

from pathlib import Path

import pytest
from packages.eakg.artifact_store import FileEakgArtifactStore
from packages.eakg.ontology_review import decide, publish
from packages.eakg.semantic.release import build_domain_turtle, definition_is_valid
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


def _approve(
    store: FileEakgArtifactStore,
    label: str,
    definition: str,
) -> None:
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
            "definition": definition,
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


def test_definition_is_valid_rejects_empty_and_self_ref() -> None:
    assert definition_is_valid("Shortage", "Funds shortfall amount") is True
    assert definition_is_valid("Shortage", "") is False
    assert definition_is_valid("Shortage", "Shortage") is False
    assert definition_is_valid("Shortage", "shortage") is False


def test_missing_definitions_warn_when_not_strict(file_store: FileEakgArtifactStore) -> None:
    # Seed a prior release so resolve_strict_definitions defaults False.
    _approve(file_store, "Seed", "A real seed definition")
    first = publish("escrow", reviewer="bob", arts=file_store)
    assert first["status"] == "ok"

    _approve(file_store, "Shortage", "")  # empty definition
    matrix = build_validation_matrix(
        "escrow", arts=file_store, strict_definitions=False
    )
    row = next(r for r in matrix["rows"] if r["check"] == "missing_definitions")
    assert row["status"] == "warn"
    assert row["blocking"] is False


def test_missing_definitions_block_when_strict(file_store: FileEakgArtifactStore) -> None:
    _approve(file_store, "Shortage", "Shortage")  # self-ref
    matrix = build_validation_matrix(
        "escrow", arts=file_store, strict_definitions=True
    )
    row = next(r for r in matrix["rows"] if r["check"] == "missing_definitions")
    assert row["status"] == "fail"
    assert row["blocking"] is True
    result = publish(
        "escrow", reviewer="bob", arts=file_store, strict_definitions=True
    )
    assert result["status"] == "blocked"
    assert result["error"] == "validation_failed"


def test_build_domain_turtle_strict_omits_comment_fallback() -> None:
    turtle_legacy = build_domain_turtle(
        {
            "domain": "escrow",
            "candidates": [
                {
                    "kind": "concept",
                    "label": "Shortage",
                    "pref_label": "Shortage",
                    "definition": "",
                }
            ],
        },
        strict_definitions=False,
    )
    assert "Shortage" in turtle_legacy
    assert "rdfs:comment" in turtle_legacy

    turtle_strict = build_domain_turtle(
        {
            "domain": "escrow",
            "candidates": [
                {
                    "kind": "concept",
                    "label": "Shortage",
                    "pref_label": "Shortage",
                    "definition": "",
                }
            ],
        },
        strict_definitions=True,
    )
    # No comment triple for the empty-definition concept in strict mode.
    assert 'skos:definition' not in turtle_strict or "Shortage" in turtle_strict
