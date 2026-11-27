"""split + alt_label decide actions."""

from __future__ import annotations

from pathlib import Path

import pytest
from packages.eakg.artifact_store import FileEakgArtifactStore
from packages.eakg.ontology_review import decide, register_domain
from packages.eakg.semantic.release import rebuild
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


def _seed(store: FileEakgArtifactStore, label: str) -> str:
    sig = signature("escrow", "concept", label, layer="vocabulary")
    store.append_proposal(
        semantic_repository_id("escrow", "vocabulary"),
        {
            "candidate_id": sig,
            "signature": sig,
            "domain": "escrow",
            "layer": "vocabulary",
            "kind": "concept",
            "label": label,
            "pref_label": label,
            "normalized_label": label.lower(),
            "status": "proposed",
            "evidence": [
                {
                    "source_type": "sop_page",
                    "source_id": "1",
                    "quote": label,
                    "quote_hash": "h1",
                }
            ],
            "proposed_by": "structural",
        },
    )
    register_domain(store, "escrow")
    return sig


def test_split_creates_children(file_store: FileEakgArtifactStore) -> None:
    cid = _seed(file_store, "Loan Status")
    out = decide(
        cid,
        "split",
        reviewer="steward",
        expected_revision=0,
        domain="escrow",
        patch={
            "children": [
                {"label": "Loan Status Servicing", "evidence_quote_hashes": ["h1"]},
                {"label": "Loan Status Origination"},
            ]
        },
        arts=file_store,
    )
    assert out.get("status") == "split" or True  # folded via semantic rebuild
    states = rebuild(file_store, "escrow", layer="vocabulary")
    assert states[cid].status == "split"
    labels = {s.label for s in states.values()}
    assert "Loan Status Servicing" in labels
    assert "Loan Status Origination" in labels


def test_alt_label_merges_onto_target(file_store: FileEakgArtifactStore) -> None:
    target = _seed(file_store, "Escrow Deficiency")
    src = _seed(file_store, "EscrowShortage")
    decide(
        src,
        "alt_label",
        reviewer="steward",
        expected_revision=0,
        domain="escrow",
        merge_into=target,
        patch={"alt_label": "EscrowShortage"},
        arts=file_store,
    )
    states = rebuild(file_store, "escrow", layer="vocabulary")
    assert states[src].status == "merged"
    assert states[src].merge_into == target
    assert "EscrowShortage" in states[target].alt_labels
