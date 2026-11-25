"""Governance identity rules (ADR-036 amendment)."""

from __future__ import annotations

from pathlib import Path

import pytest
from packages.eakg.artifact_store import FileEakgArtifactStore
from packages.eakg.ontology_review import decide, publish
from packages.eakg.semantic.governance import (
    GovernanceError,
    assert_decide_allowed,
    assert_publish_allowed,
    candidate_history,
    put_governance,
)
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


def _seed_vocab(store: FileEakgArtifactStore, *, proposed_by: str = "alice") -> str:
    domain = "escrow"
    sig = signature(domain, "concept", "Shortage", layer="vocabulary")
    store.append_proposal(
        semantic_repository_id(domain, "vocabulary"),
        {
            "candidate_id": sig,
            "domain": domain,
            "layer": "vocabulary",
            "kind": "concept",
            "label": "Shortage",
            "pref_label": "Shortage",
            "normalized_label": "shortage",
            "signature": sig,
            "status": "proposed",
            "source": "structural",
            "proposed_by": proposed_by,
            "definition": "Amount below required escrow balance.",
            "evidence": [{"page_id": "1", "quote": "Shortage"}],
            "created_at": "2026-01-01T00:00:00Z",
            "updated_at": "2026-01-01T00:00:00Z",
        },
    )
    return sig


def test_denylist_blocks_approve(file_store: FileEakgArtifactStore) -> None:
    cid = _seed_vocab(file_store)
    with pytest.raises(GovernanceError) as exc:
        decide(
            cid,
            "approve",
            reviewer="anonymous",
            expected_revision=0,
            domain="escrow",
            arts=file_store,
        )
    assert exc.value.code == "reviewer_denied"


def test_self_approval_blocked(file_store: FileEakgArtifactStore) -> None:
    cid = _seed_vocab(file_store, proposed_by="alice")
    with pytest.raises(GovernanceError) as exc:
        decide(
            cid,
            "approve",
            reviewer="alice",
            expected_revision=0,
            domain="escrow",
            arts=file_store,
        )
    assert exc.value.code == "self_approval"


def test_owner_only_publish(file_store: FileEakgArtifactStore) -> None:
    cid = _seed_vocab(file_store, proposed_by="alice")
    decide(
        cid,
        "approve",
        reviewer="bob",
        expected_revision=0,
        domain="escrow",
        arts=file_store,
    )
    put_governance(
        "escrow",
        owners={"*": ["steward"]},
        created_by="steward",
        arts=file_store,
    )
    blocked = publish("escrow", reviewer="bob", arts=file_store)
    assert blocked["status"] == "blocked"
    assert blocked["code"] == "owner_required"

    ok = publish("escrow", reviewer="steward", arts=file_store)
    assert ok["status"] == "ok"
    assert ok.get("governance") == "ok"


def test_unconfigured_publish_allowed(file_store: FileEakgArtifactStore) -> None:
    cid = _seed_vocab(file_store, proposed_by="alice")
    decide(
        cid,
        "approve",
        reviewer="bob",
        expected_revision=0,
        domain="escrow",
        arts=file_store,
    )
    # No governance record → unconfigured back-compat.
    status = assert_publish_allowed(
        reviewer="bob", domain="escrow", arts=file_store
    )
    assert status["governance"] == "unconfigured"
    result = publish("escrow", reviewer="bob", arts=file_store)
    assert result["status"] == "ok"
    assert result.get("governance") == "unconfigured"


def test_candidate_history(file_store: FileEakgArtifactStore) -> None:
    cid = _seed_vocab(file_store, proposed_by="alice")
    decide(
        cid,
        "approve",
        reviewer="bob",
        expected_revision=0,
        domain="escrow",
        arts=file_store,
    )
    events = candidate_history(cid, domain="escrow", arts=file_store)
    assert len(events) >= 1
    assert events[0]["action"] == "approve"


def test_assert_decide_ai_source_self() -> None:
    with pytest.raises(GovernanceError):
        assert_decide_allowed(
            action="approve",
            reviewer="llm",
            candidate={"proposed_by": "", "source": "llm"},
            domain="escrow",
        )
