"""Tests for ADR-038 Phase 2: sense suggestions, decide() sense actions, and no-auto-merge guard."""

from __future__ import annotations

from pathlib import Path

import pytest

from packages.common.providers.embedding import EmbeddingResult
from packages.eakg.artifact_store import FileEakgArtifactStore
from packages.eakg.ontology_review import decide
from packages.eakg.semantic.release import rebuild
from packages.eakg.semantic.sense_suggestions import (
    SENSE_ACTIONS,
    suggest_senses_sync,
)
from packages.eakg.semantic.state import SemanticCandidate, semantic_repository_id


class _FakeEmbedder:
    def __init__(self, vectors: dict[str, list[float]]) -> None:
        self._vectors = vectors

    async def embed(self, text: str) -> EmbeddingResult:
        vec = self._vectors.get(text, [1.0, 0.0])
        return EmbeddingResult(vector=vec, model="fake-embed", dimensions=len(vec))

    async def embed_batch(self, texts: list[str]) -> list[EmbeddingResult]:
        return [await self.embed(t) for t in texts]

    async def health(self) -> dict[str, object]:
        return {"status": "ok"}


def _make_store(tmp_path: Path) -> FileEakgArtifactStore:
    store = FileEakgArtifactStore(
        tmp_path / "artifacts",
        registry_path=tmp_path / "registry.json",
    )
    store.ensure_schema()
    return store


def test_sense_suggestions_restricted_to_vocabulary_triaged() -> None:
    metadata_cand = SemanticCandidate(
        candidate_id="c_meta",
        domain="servicing",
        layer="vocabulary",
        kind="concept",
        label="Effective Date",
        normalized_label="effective date",
        signature="c_meta",
        suggested_layer="metadata",
        definitions=[
            {"definition_id": "d1", "text": "Date policy takes effect.", "context": {"department": "Billing"}, "evidence_refs": ["q1"], "quote_grounded": True},
            {"definition_id": "d2", "text": "Date ticket is opened.", "context": {"department": "Support"}, "evidence_refs": ["q2"], "quote_grounded": True},
        ],
    )
    assert suggest_senses_sync(metadata_cand) == []

    ontology_cand = SemanticCandidate(
        candidate_id="c_ont",
        domain="servicing",
        layer="ontology",
        kind="class",
        label="Customer",
        normalized_label="customer",
        signature="c_ont",
        suggested_layer="vocabulary",
        definitions=metadata_cand.definitions,
    )
    assert suggest_senses_sync(ontology_cand) == []


def test_sense_suggestions_signals_and_no_auto_merge_guard() -> None:
    d1_text = "Account holder billed monthly for loan servicing fees."
    d2_text = "Borrower or authorized contact opening a support ticket."
    embedder = _FakeEmbedder(
        {
            d1_text: [1.0, 0.0],
            d2_text: [0.0, 1.0],
        }
    )
    cand = SemanticCandidate(
        candidate_id="c_cust",
        domain="servicing",
        layer="vocabulary",
        kind="concept",
        label="Customer",
        normalized_label="customer",
        signature="c_cust",
        suggested_layer="vocabulary",
        status="proposed",
        definitions=[
            {
                "definition_id": "d_bill",
                "text": d1_text,
                "context": {"department": "Billing", "application": "billing-ledger", "process": "invoicing"},
                "evidence_refs": ["q_bill"],
                "quote_grounded": True,
                "status": "unverified",
            },
            {
                "definition_id": "d_supp",
                "text": d2_text,
                "context": {"department": "Support", "application": "support-desk", "process": "ticketing"},
                "evidence_refs": ["q_supp"],
                "quote_grounded": True,
                "status": "unverified",
            },
        ],
    )

    suggestions = suggest_senses_sync(cand, embedder=embedder)
    assert len(suggestions) == 1
    s = suggestions[0]
    assert s["suggested_action"] == "different_concept"
    assert s["signals"]["embedding_distance"] == 1.0
    assert s["signals"]["context_divergence"] == 1.0
    assert s["signals"]["evidence_overlap"] == 0.0
    assert s["signals"]["distance_method"] == "cosine"
    assert s["requires_review"] is True

    # Guard: suggest_senses must NEVER auto-merge or mutate candidate state
    assert cand.status == "proposed"
    assert cand.merge_into is None
    assert cand.concept_id is None
    assert len(cand.definitions) == 2


def test_sense_suggestions_against_approved_concept() -> None:
    d_text = "Account holder billed monthly for servicing."
    approved_text = "Account holder billed monthly for servicing."
    embedder = _FakeEmbedder({d_text: [1.0, 0.0], approved_text: [1.0, 0.0]})
    cand = SemanticCandidate(
        candidate_id="c_new",
        domain="servicing",
        layer="vocabulary",
        kind="concept",
        label="Customer",
        normalized_label="customer",
        signature="c_new",
        suggested_layer="vocabulary",
        definitions=[
            {
                "definition_id": "d1",
                "text": d_text,
                "context": {"department": "Support"},
                "evidence_refs": ["q1"],
                "quote_grounded": True,
            }
        ],
    )
    approved = SemanticCandidate(
        candidate_id="c_approved",
        domain="servicing",
        layer="vocabulary",
        kind="concept",
        label="Customer",
        normalized_label="customer",
        signature="c_approved",
        status="approved",
        definition=approved_text,
        definitions=[
            {
                "definition_id": "d_old",
                "text": approved_text,
                "context": {"department": "Billing"},
                "status": "approved",
            }
        ],
        evidence=[{"quote_hash": "q_old"}],
    )
    suggestions = suggest_senses_sync(cand, approved_concepts=[approved], embedder=embedder)
    assert len(suggestions) == 1
    assert suggestions[0]["suggested_action"] == "contextual_definition"
    assert suggestions[0]["signals"]["existing_approved_match"] == "c_approved"
    assert suggestions[0]["signals"]["context_divergence"] == 1.0
    assert suggestions[0]["requires_review"] is True


def test_decide_sense_actions_require_rationale_and_split_definitions(tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    repo = semantic_repository_id("servicing", "vocabulary")
    store.append_proposal(
        repo,
        {
            "candidate_id": "c_cust",
            "signature": "c_cust",
            "domain": "servicing",
            "layer": "vocabulary",
            "kind": "concept",
            "label": "Customer",
            "normalized_label": "customer",
            "status": "proposed",
            "suggested_layer": "vocabulary",
            "definitions": [
                {"definition_id": "d1", "text": "Billing party responsible for invoices.", "status": "unverified"},
                {"definition_id": "d2", "text": "Support caller opening a ticket.", "status": "unverified"},
            ],
        },
    )

    for action in sorted(SENSE_ACTIONS):
        with pytest.raises(ValueError, match="requires a non-empty rationale"):
            decide(
                "c_cust",
                action,
                reviewer="steward_alice",
                expected_revision=0,
                domain="servicing",
                arts=store,
            )

    with pytest.raises(ValueError, match="definition_ids"):
        decide(
            "c_cust",
            "different_concept",
            reviewer="steward_alice",
            expected_revision=0,
            domain="servicing",
            rationale="Needs split.",
            arts=store,
        )

    res = decide(
        "c_cust",
        "different_concept",
        reviewer="steward_alice",
        expected_revision=0,
        domain="servicing",
        rationale="Billing and Support define distinct entities.",
        patch={"definition_ids": ["d2"]},
        arts=store,
    )
    assert res["status"] == "proposed"
    assert res["merge_into"] is None
    assert len(res["definitions"]) == 1
    assert res["definitions"][0]["definition_id"] == "d1"
    assert len(res["sense_decisions"]) == 1
    assert res["sense_decisions"][0]["rationale"] == "Billing and Support define distinct entities."
    child_id = res["sense_decisions"][0]["child_candidate_id"]
    assert child_id

    rebuilt = rebuild(store, "servicing", layer="vocabulary")
    parent = rebuilt["c_cust"]
    assert parent.concept_id is None
    assert len(parent.definitions) == 1
    assert parent.definitions[0]["definition_id"] == "d1"
    child = rebuilt[child_id]
    assert child.concept_id and child.concept_id.startswith("cid-")
    assert len(child.definitions) == 1
    assert child.definitions[0]["definition_id"] == "d2"
    assert child.merge_into is None
