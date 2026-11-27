"""Structured corroboration."""

from __future__ import annotations

from pathlib import Path

import pytest
from packages.eakg.artifact_store import FileEakgArtifactStore
from packages.eakg.semantic.release import rebuild
from packages.eakg.semantic.state import (
    fold_candidates,
    normalize_label,
    semantic_repository_id,
    signature,
)
from packages.eakg.semantic.structured_vocab import is_boilerplate, run_structured_corroboration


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


def test_boilerplate_filter() -> None:
    assert is_boilerplate("Get")
    assert is_boilerplate("Dto")
    assert not is_boilerplate("EscrowDeficiency")


@pytest.mark.asyncio
async def test_corroborate_matched_identifier(file_store: FileEakgArtifactStore) -> None:
    label = "Escrow Deficiency"
    sig = signature("escrow", "concept", label, layer="vocabulary")
    file_store.append_proposal(
        semantic_repository_id("escrow", "vocabulary"),
        {
            "candidate_id": sig,
            "signature": sig,
            "domain": "escrow",
            "layer": "vocabulary",
            "kind": "concept",
            "label": label,
            "pref_label": label,
            "normalized_label": normalize_label(label),
            "status": "approved",
            "hidden_labels": [],
            "alt_labels": [],
            "evidence": [],
            "proposed_by": "structural",
        },
    )
    file_store.put_kv(
        "semantic.structured_index.escrow",
        {
            "symbols": [
                {
                    "name": "EscrowDeficiency",
                    "source_type": "roslyn_symbol",
                    "source_id": "Acme.EscrowDeficiency",
                    "repository_id": "acme",
                    "locator": {"file": "Escrow.cs", "line": 10},
                },
                {"name": "Get", "source_type": "roslyn_symbol", "source_id": "x"},
            ],
            "enums": [
                {
                    "name": "ShortageStatus",
                    "repository_id": "acme",
                    "values": ["Open", "Cured"],
                    "source_type": "openapi_schema",
                    "source_id": "ShortageStatus",
                }
            ],
        },
    )
    report = await run_structured_corroboration(
        {"domain": "escrow", "_arts": file_store, "allow_unmatched_structured": False}
    )
    assert report["status"] == "ok"
    assert report["corroborated"] >= 1
    assert report["allowed_values_written"] == 2
    props = file_store.read_proposals(semantic_repository_id("escrow", "vocabulary"))
    assert any("EscrowDeficiency" in (p.get("hidden_labels") or []) for p in props)


@pytest.mark.asyncio
async def test_two_corroborations_keep_both_hidden_labels(
    file_store: FileEakgArtifactStore,
) -> None:
    label = "Escrow Deficiency"
    sig = signature("escrow", "concept", label, layer="vocabulary")
    repo = semantic_repository_id("escrow", "vocabulary")
    file_store.append_proposal(
        repo,
        {
            "candidate_id": sig,
            "signature": sig,
            "domain": "escrow",
            "layer": "vocabulary",
            "kind": "concept",
            "label": label,
            "pref_label": label,
            "normalized_label": normalize_label(label),
            "status": "proposed",
            "hidden_labels": [],
            "alt_labels": [],
            "evidence": [],
            "proposed_by": "structural",
        },
    )
    file_store.put_kv(
        "semantic.structured_index.escrow",
        {
            "symbols": [
                {
                    "name": "EscrowDeficiency",
                    "source_type": "roslyn_symbol",
                    "source_id": "Acme.EscrowDeficiency",
                    "repository_id": "acme",
                    "locator": {"file": "Escrow.cs", "line": 10},
                }
            ],
            "enums": [],
        },
    )
    await run_structured_corroboration({"domain": "escrow", "_arts": file_store})
    file_store.put_kv(
        "semantic.structured_index.escrow",
        {
            "symbols": [
                {
                    "name": "Escrow_Deficiency",
                    "source_type": "openapi_schema",
                    "source_id": "Escrow_Deficiency",
                    "repository_id": "acme",
                    "locator": {"pointer": "#/components/schemas/Escrow_Deficiency"},
                }
            ],
            "enums": [],
        },
    )
    await run_structured_corroboration({"domain": "escrow", "_arts": file_store})
    folded = fold_candidates(
        file_store.read_proposals(repo),
        file_store.read_decisions(),
        domain="escrow",
        layer="vocabulary",
    )
    hid = folded[sig].hidden_labels
    assert "EscrowDeficiency" in hid
    assert "Escrow_Deficiency" in hid
    # release rebuild must preserve both
    states = rebuild(file_store, "escrow", layer="vocabulary")
    assert "EscrowDeficiency" in states[sig].hidden_labels
    assert "Escrow_Deficiency" in states[sig].hidden_labels
