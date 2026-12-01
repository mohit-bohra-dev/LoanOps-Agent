"""Tests for ADR-038 Phase 5/6: GET /ontology/concepts/resolve & resolve_concepts()."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from apps.agent_api.main import app
from packages.eakg.artifact_store import FileEakgArtifactStore
from packages.eakg.ontology_review import decide
from packages.eakg.semantic.concept_resolve import resolve_concepts
from packages.eakg.semantic.release import publish
from packages.eakg.semantic.state import semantic_repository_id


def _make_store(tmp_path: Path) -> FileEakgArtifactStore:
    store = FileEakgArtifactStore(
        tmp_path / "artifacts",
        registry_path=tmp_path / "registry.json",
    )
    store.ensure_schema()
    return store


def _approve_def(store: FileEakgArtifactStore, cid: str, def_id: str, rev: int) -> int:
    decide(
        cid,
        "modify",
        reviewer="steward_alice",
        expected_revision=rev,
        domain="servicing",
        patch={"definition_status": {"definition_id": def_id, "status": "approved"}},
        arts=store,
    )
    return rev + 1


def test_resolve_concepts_published_context_and_candidates_flag(tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    repo = semantic_repository_id("servicing", "vocabulary")
    store.append_proposal(
        repo,
        {
            "candidate_id": "c_bill",
            "signature": "c_bill",
            "domain": "servicing",
            "layer": "vocabulary",
            "kind": "concept",
            "label": "Customer",
            "normalized_label": "customer",
            "definition": "Account holder billed monthly.",
            "status": "proposed",
            "definitions": [
                {
                    "definition_id": "d_bill",
                    "text": "Account holder billed monthly.",
                    "context": {
                        "department": "Billing",
                        "domain": "servicing",
                        "application": "billing-ledger",
                        "process": "invoicing",
                    },
                    "status": "unverified",
                }
            ],
        },
    )
    store.append_proposal(
        repo,
        {
            "candidate_id": "c_supp",
            "signature": "c_supp",
            "domain": "servicing",
            "layer": "vocabulary",
            "kind": "concept",
            "label": "Customer",
            "normalized_label": "customer",
            "definition": "Borrower opening a support ticket.",
            "status": "proposed",
            "definitions": [
                {
                    "definition_id": "d_supp",
                    "text": "Borrower opening a support ticket.",
                    "context": {
                        "department": "Support",
                        "domain": "servicing",
                        "application": "support-desk",
                        "process": "case-resolution",
                    },
                    "status": "unverified",
                }
            ],
        },
    )
    store.append_proposal(
        repo,
        {
            "candidate_id": "c_draft",
            "signature": "c_draft",
            "domain": "servicing",
            "layer": "vocabulary",
            "kind": "concept",
            "label": "Customer",
            "normalized_label": "customer",
            "definition": "Compliance draft definition.",
            "status": "proposed",
            "definitions": [
                {
                    "definition_id": "d_comp",
                    "text": "Compliance draft definition.",
                    "context": {"department": "Compliance"},
                    "status": "unverified",
                }
            ],
        },
    )
    store.append_proposal(
        repo,
        {
            "candidate_id": "c_rejected",
            "signature": "c_rejected",
            "domain": "servicing",
            "layer": "vocabulary",
            "kind": "concept",
            "label": "Customer",
            "normalized_label": "customer",
            "definition": "Rejected noise.",
            "status": "proposed",
            "definitions": [
                {
                    "definition_id": "d_rej",
                    "text": "Rejected noise.",
                    "context": {"department": "Billing"},
                    "status": "unverified",
                }
            ],
        },
    )

    rev_bill = _approve_def(store, "c_bill", "d_bill", 0)
    rev_supp = _approve_def(store, "c_supp", "d_supp", 0)
    decide("c_bill", "approve", reviewer="steward_alice", expected_revision=rev_bill, domain="servicing", arts=store)
    decide("c_supp", "approve", reviewer="steward_alice", expected_revision=rev_supp, domain="servicing", arts=store)
    decide("c_rejected", "reject", reviewer="steward_alice", expected_revision=0, domain="servicing", reason="noise", arts=store)

    pub = publish("servicing", reviewer="steward_alice", arts=store)
    assert pub["status"] == "ok"

    # Without context filter: returns both published senses and ambiguous=True
    res_all = resolve_concepts("Customer", domain="servicing", arts=store)
    assert res_all["count"] == 2
    assert res_all["ambiguous"] is True
    assert all(s["authoritative"] is True for s in res_all["senses"])
    assert all(len(s["definitions"]) == 1 for s in res_all["senses"])

    # With department=Billing: narrows to 1 authoritative sense, ambiguous=False
    res_bill = resolve_concepts("Customer", domain="servicing", department="Billing", arts=store)
    assert res_bill["count"] == 1
    assert res_bill["ambiguous"] is False
    assert res_bill["senses"][0]["candidate_id"] == "c_bill"
    assert res_bill["senses"][0]["authoritative"] is True
    assert res_bill["senses"][0]["context_match"] == "exact"

    # Unpublished Compliance sense excluded unless include_candidates=True
    res_comp_pub = resolve_concepts("Customer", domain="servicing", department="Compliance", arts=store)
    assert res_comp_pub["count"] == 0

    res_comp_cand = resolve_concepts(
        "Customer",
        domain="servicing",
        department="Compliance",
        include_candidates=True,
        arts=store,
    )
    assert res_comp_cand["count"] == 1
    assert res_comp_cand["senses"][0]["candidate_id"] == "c_draft"
    assert res_comp_cand["senses"][0]["authoritative"] is False

    # Rejected candidates never surface even with include_candidates
    res_inc = resolve_concepts(
        "Customer", domain="servicing", include_candidates=True, arts=store
    )
    ids = {s["candidate_id"] for s in res_inc["senses"]}
    assert "c_rejected" not in ids


def test_resolve_endpoint_route(monkeypatch: object, tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    monkeypatch.setattr(  # type: ignore[attr-defined]
        "packages.eakg.semantic.concept_resolve.get_eakg_artifact_store",
        lambda: store,
    )
    client = TestClient(app)
    resp = client.get("/ontology/concepts/resolve?term=Customer&domain=servicing")
    assert resp.status_code == 200
    body = resp.json()
    assert body["term"] == "Customer"
    assert body["count"] == 0
    assert body["ambiguous"] is False
