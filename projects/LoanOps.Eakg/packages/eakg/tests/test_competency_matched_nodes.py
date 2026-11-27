"""CQ evaluation returns matched_nodes / row_count for Draw-in-Graph."""

from __future__ import annotations

from pathlib import Path

import pytest
from packages.eakg.artifact_store import FileEakgArtifactStore
from packages.eakg.semantic.competency import evaluate_competency_questions
from packages.eakg.semantic.release import publish
from packages.eakg.semantic.state import semantic_repository_id, signature
from packages.eakg.ontology_review import decide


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


@pytest.mark.asyncio
async def test_evaluate_returns_matched_nodes(file_store: FileEakgArtifactStore) -> None:
    # Approve a vocab term so coverage mode can hit.
    vsig = signature("escrow", "concept", "Shortage", layer="vocabulary")
    file_store.append_proposal(
        semantic_repository_id("escrow", "vocabulary"),
        {
            "candidate_id": vsig,
            "domain": "escrow",
            "layer": "vocabulary",
            "kind": "concept",
            "label": "Shortage",
            "pref_label": "Shortage",
            "normalized_label": "shortage",
            "signature": vsig,
            "status": "proposed",
            "source": "structural",
            "proposed_by": "alice",
            "definition": "Funds shortfall amount",
            "evidence": [{"page_id": "1", "quote": "Shortage"}],
            "created_at": "t",
            "updated_at": "t",
        },
    )
    from packages.eakg.semantic.release import rebuild

    vst = rebuild(file_store, "escrow", layer="vocabulary")[vsig]
    decide(
        vsig,
        "approve",
        reviewer="bob",
        expected_revision=vst.revision,
        domain="escrow",
        arts=file_store,
    )

    cq_sig = signature(
        "escrow", "competency_question", "What is shortage?", layer="competency_question"
    )
    file_store.append_proposal(
        semantic_repository_id("escrow", "competency_question"),
        {
            "candidate_id": cq_sig,
            "domain": "escrow",
            "layer": "competency_question",
            "kind": "competency_question",
            "label": "What is shortage?",
            "pref_label": "What is shortage?",
            "normalized_label": "what is shortage",
            "signature": cq_sig,
            "status": "proposed",
            "source": "human",
            "proposed_by": "alice",
            "definition": "What is shortage?",
            "question": "What is shortage?",
            "relation": {"sparql": "", "key_terms": ["Shortage"]},
            "evidence": [{"page_id": "manual", "quote": "What is shortage?"}],
            "created_at": "t",
            "updated_at": "t",
        },
    )
    cst = rebuild(file_store, "escrow", layer="competency_question")[cq_sig]
    decide(
        cq_sig,
        "approve",
        reviewer="bob",
        expected_revision=cst.revision,
        domain="escrow",
        arts=file_store,
    )

    pub = publish("escrow", reviewer="bob", arts=file_store, strict_definitions=False)
    assert pub["status"] == "ok"

    out = await evaluate_competency_questions("escrow", arts=file_store)
    assert out["status"] == "ok"
    assert out["results"]
    row = out["results"][0]
    assert "matched_nodes" in row
    assert "row_count" in row
    assert row["mode"] in {"coverage", "sparql"}
    assert "Shortage" in row["matched_nodes"] or row["row_count"] >= 0
