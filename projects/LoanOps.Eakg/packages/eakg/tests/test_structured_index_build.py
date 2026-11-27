"""structured_index_build producer + corroborate-only end-to-end."""

from __future__ import annotations

from pathlib import Path

import pytest
from packages.eakg.artifact_store import FileEakgArtifactStore
from packages.eakg.semantic.state import normalize_label, semantic_repository_id, signature
from packages.eakg.semantic.structured_index_build import build_structured_index
from packages.eakg.semantic.structured_vocab import run_structured_corroboration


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


def _iface(rid: str = "escrow") -> dict[str, object]:
    return {
        "repository_id": rid,
        "application_id": rid,
        "commit_sha": "abc123",
        "operations": [
            {
                "key": "GET:/api/Escrow/{id}",
                "method": "GET",
                "path": "/api/Escrow/{id}",
                "controller": "EscrowController",
                "action": "EscrowDeficiency",
                "evidence": [
                    {
                        "repository_id": rid,
                        "commit_sha": "abc123",
                        "file_path": "EscrowController.cs",
                        "line_start": 42,
                        "line_end": 50,
                        "detector_id": "dotnet",
                        "detector_version": "1",
                        "confidence": 1.0,
                    }
                ],
            }
        ],
    }


def _openapi() -> dict[str, object]:
    return {
        "paths": {
            "/api/x": {
                "get": {"operationId": "GetEscrowDeficiency"},
            }
        },
        "components": {
            "schemas": {
                "EscrowDeficiency": {"type": "object"},
                "ShortageStatus": {"type": "string", "enum": ["Open", "Cured"]},
            }
        },
    }


def test_no_repos_skips(file_store: FileEakgArtifactStore) -> None:
    report = build_structured_index({"domain": "escrow", "_arts": file_store})
    assert report["status"] == "no_repos"
    assert report["written"] is False


def test_build_shape_and_idempotence(file_store: FileEakgArtifactStore) -> None:
    file_store.put_interface("escrow", _iface())
    file_store.put_openapi(
        "escrow",
        "dev",
        pointer={"content_hash": "x"},
        spec=_openapi(),
    )
    r1 = build_structured_index(
        {"domain": "escrow", "_arts": file_store, "repository_ids": ["escrow"]}
    )
    assert r1["status"] == "ok"
    assert r1["written"] is True
    assert r1["symbols"] >= 4  # key, controller, action + schemas/ops
    assert r1["enums"] == 1
    blob = file_store.get_kv("semantic.structured_index.escrow")
    assert isinstance(blob, dict)
    names = {s["name"] for s in blob["symbols"]}
    assert "EscrowDeficiency" in names
    assert "EscrowController" in names
    assert "ShortageStatus" in {e["name"] for e in blob["enums"]}
    assert blob["enums"][0]["values"] == ["Open", "Cured"]

    r2 = build_structured_index(
        {"domain": "escrow", "_arts": file_store, "repository_ids": ["escrow"]}
    )
    assert r2["unchanged"] is True
    assert r2["written"] is False


def test_domain_filter_skips_other_repo(file_store: FileEakgArtifactStore) -> None:
    file_store.put_interface("fees", _iface("fees"))
    report = build_structured_index(
        {"domain": "escrow", "_arts": file_store, "repository_ids": ["escrow"]}
    )
    assert report["status"] == "ok"
    assert report["symbols"] == 0
    assert report["repositories"] == []


@pytest.mark.asyncio
async def test_build_then_corroborate_no_new_pref_terms(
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
    file_store.put_interface("escrow", _iface())
    file_store.put_openapi(
        "escrow", "dev", pointer={"content_hash": "x"}, spec=_openapi()
    )
    build_structured_index(
        {"domain": "escrow", "_arts": file_store, "repository_ids": ["escrow"]}
    )
    before = len(file_store.read_proposals(repo))
    report = await run_structured_corroboration(
        {
            "domain": "escrow",
            "_arts": file_store,
            "allow_unmatched_structured": False,
            "repository_ids": ["escrow"],
        }
    )
    assert report["corroborated"] >= 1
    assert report.get("unmatched_written", 0) == 0
    after = file_store.read_proposals(repo)
    # only corroborating proposals for existing sig — no new preferred signatures
    new = after[before:]
    assert all(p.get("candidate_id") == sig for p in new)
    assert any("EscrowDeficiency" in (p.get("hidden_labels") or []) for p in new)
