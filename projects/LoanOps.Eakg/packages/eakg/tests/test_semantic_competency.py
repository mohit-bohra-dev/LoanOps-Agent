"""Competency-question layer tests (ADR-036 amendment)."""

from __future__ import annotations

from pathlib import Path

import pytest
from packages.eakg.artifact_store import FileEakgArtifactStore
from packages.eakg.ontology_review import decide, publish
from packages.eakg.semantic.competency import (
    add_competency_question,
    evaluate_competency_questions,
    suggest_competency_questions,
)
from packages.eakg.semantic.state import semantic_repository_id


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


def test_human_add_competency(file_store: FileEakgArtifactStore) -> None:
    out = add_competency_question(
        "escrow",
        question="When is an Escrow Analysis required?",
        author="analyst",
        key_terms=["Escrow Analysis"],
        arts=file_store,
    )
    assert out["status"] == "ok"
    props = file_store.read_proposals(semantic_repository_id("escrow", "competency_question"))
    assert props
    assert props[0]["source"] == "human"
    assert props[0]["proposed_by"] == "analyst"
    assert props[0]["status"] == "proposed"


@pytest.mark.asyncio
async def test_llm_suggest_stays_proposed(
    file_store: FileEakgArtifactStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    file_store.put_kv(
        "docs.crawl_manifest",
        {
            "pages": {
                "1": {
                    "path": "escrow/a.md",
                    "title": "Escrow",
                    "space_key": "SC",
                    "version": "1",
                }
            }
        },
    )
    body = "# Escrow\n\nEscrow Analysis covers shortage and overage.\n"
    file_store.put_sop_page("escrow/a.md", body)

    class _Chat:
        async def complete(self, *a: object, **k: object) -> object:
            return type(
                "R",
                (),
                {
                    "content": (
                        '[{"question":"What is Escrow Analysis?",'
                        '"key_terms":["Escrow Analysis"],'
                        '"quote":"Escrow Analysis covers shortage and overage."}]'
                    )
                },
            )()

    monkeypatch.setattr(
        "packages.common.providers.factory.get_chat_provider", lambda: _Chat()
    )
    report = await suggest_competency_questions(
        {"domain": "escrow", "max_sections": 5, "_arts": file_store}
    )
    assert report["status"] == "ok"
    assert report["candidates_written"] >= 1
    props = file_store.read_proposals(semantic_repository_id("escrow", "competency_question"))
    assert all(p.get("status") == "proposed" for p in props)
    assert all(p.get("proposed_by") == "llm" for p in props)


@pytest.mark.asyncio
async def test_evaluate_coverage(file_store: FileEakgArtifactStore) -> None:
    add_competency_question(
        "escrow",
        question="What is Shortage?",
        author="analyst",
        key_terms=["Shortage"],
        arts=file_store,
    )
    from packages.eakg.semantic.release import rebuild

    states = rebuild(file_store, "escrow", layer="competency_question")
    for cid, st in states.items():
        decide(
            cid,
            "approve",
            reviewer="steward",
            expected_revision=st.revision,
            domain="escrow",
            arts=file_store,
        )
    # Seed a vocab concept and publish so release exists.
    from packages.eakg.semantic.state import signature

    sig = signature("escrow", "concept", "Shortage", layer="vocabulary")
    file_store.append_proposal(
        semantic_repository_id("escrow", "vocabulary"),
        {
            "candidate_id": sig,
            "domain": "escrow",
            "layer": "vocabulary",
            "kind": "concept",
            "label": "Shortage",
            "pref_label": "Shortage",
            "normalized_label": "shortage",
            "signature": sig,
            "status": "proposed",
            "source": "structural",
            "proposed_by": "alice",
            "evidence": [{"page_id": "1", "quote": "Shortage"}],
            "created_at": "t",
            "updated_at": "t",
        },
    )
    vst = rebuild(file_store, "escrow", layer="vocabulary")[sig]
    decide(
        sig,
        "approve",
        reviewer="steward",
        expected_revision=vst.revision,
        domain="escrow",
        arts=file_store,
    )
    pub = publish("escrow", reviewer="steward", arts=file_store)
    assert pub["status"] == "ok"
    ev = await evaluate_competency_questions("escrow", arts=file_store)
    assert ev["status"] == "ok"
    assert ev["total"] >= 1
    assert ev["passed"] >= 1
