"""Identifier-aware normalize_label."""

from __future__ import annotations

from packages.eakg.semantic.state import normalize_label, normalize_label_v1, signature
from packages.eakg.semantic.signature_migrate import migrate_domain_signatures
from packages.eakg.artifact_store import FileEakgArtifactStore
from pathlib import Path
import pytest


def test_camel_and_phrase_share_norm() -> None:
    assert normalize_label("EscrowDeficiency") == normalize_label("escrow deficiency")
    assert normalize_label("escrow_deficiency") == "escrow deficiency"
    assert normalize_label("escrow-deficiency") == "escrow deficiency"


def test_v1_differs_on_camel() -> None:
    assert normalize_label_v1("EscrowDeficiency") == "escrowdeficiency"
    assert normalize_label("EscrowDeficiency") == "escrow deficiency"


def test_signature_stable_across_forms() -> None:
    a = signature("escrow", "concept", "EscrowDeficiency", layer="vocabulary")
    b = signature("escrow", "concept", "escrow deficiency", layer="vocabulary")
    assert a == b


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


def test_migrate_writes_remap(file_store: FileEakgArtifactStore) -> None:
    # Simulate legacy proposal with v1-ish normalized_label stored under old signature id.
    old_sig = signature("escrow", "concept", "EscrowDeficiency", layer="vocabulary")
    # Force a fake old id that won't match v2 if label was stored without split historically:
    # use normalize_label_v1 path via migrate's remap of stored signature string.
    file_store.append_proposal(
        "semantic:vocabulary:escrow",
        {
            "candidate_id": "legacy-id-1",
            "signature": "legacy-id-1",
            "domain": "escrow",
            "layer": "vocabulary",
            "kind": "concept",
            "label": "EscrowDeficiency",
            "normalized_label": "escrowdeficiency",
            "status": "proposed",
            "evidence": [],
        },
    )
    out = migrate_domain_signatures(file_store, "escrow")
    assert out["status"] == "ok"
    assert out["remap_count"] >= 1
    blob = file_store.get_kv("semantic.signature_remap.escrow")
    assert isinstance(blob, dict)
    assert blob.get("remap", {}).get("legacy-id-1") == old_sig
