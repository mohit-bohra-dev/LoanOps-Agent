"""ADR-035 Phase 2 — ontology discovery + review unit tests (no network)."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from packages.eakg.artifact_store import FileEakgArtifactStore
from packages.eakg.ontology_discovery import run_sop_to_ontology_discovery
from packages.eakg.ontology_review import (
    RevisionConflict,
    bump_semver,
    classify_change,
    decide,
    list_candidates,
    publish,
    register_domain,
)
from packages.eakg.ontology_state import (
    CandidateState,
    fold_candidates,
    normalize_label,
    ontology_repository_id,
    signature,
)


def _store(tmp_path: Path) -> FileEakgArtifactStore:
    store = FileEakgArtifactStore(tmp_path / "pipeline_store", registry_path=tmp_path / "r.yaml")
    store.ensure_schema()
    return store


# --------------------------- signature + dedupe ---------------------------
def test_signature_is_stable_and_normalized() -> None:
    a = signature("escrow", "concept", "Escrow Analysis")
    b = signature("escrow", "concept", "  escrow   analysis ")
    assert a == b  # normalization collapses case + whitespace
    assert signature("escrow", "rule", "Escrow Analysis") != a  # kind participates
    assert signature("fees", "concept", "Escrow Analysis") != a  # domain participates
    assert normalize_label("A/B  Test!") == "a b test"


def test_fold_dedupes_by_signature_and_merges_evidence(tmp_path: Path) -> None:
    arts = _store(tmp_path)
    repo = ontology_repository_id("escrow")
    sig = signature("escrow", "concept", "Escrow Analysis")
    base = {
        "candidate_id": sig,
        "domain": "escrow",
        "kind": "concept",
        "label": "Escrow Analysis",
        "signature": sig,
        "evidence": [{"page_id": "p1", "quote": "x", "quote_hash": "h1"}],
    }
    arts.append_proposal(repo, base)
    # Second discovery run: same signature, new evidence page.
    arts.append_proposal(
        repo,
        {**base, "evidence": [{"page_id": "p2", "quote": "y", "quote_hash": "h2"}]},
    )
    states = fold_candidates(arts.read_proposals(repo), arts.read_decisions(), domain="escrow")
    assert len(states) == 1
    state = states[sig]
    assert state.evidence_page_count == 2  # merged, deduped by quote_hash


def test_fold_unions_labels_and_keeps_highest_score() -> None:
    sig = signature("escrow", "concept", "Escrow Analysis", layer="vocabulary")
    props = [
        {
            "candidate_id": sig,
            "domain": "escrow",
            "layer": "vocabulary",
            "kind": "concept",
            "label": "Escrow Analysis",
            "signature": sig,
            "status": "proposed",
            "alt_labels": ["EA"],
            "hidden_labels": ["EscrowAnalysis"],
            "source_forms": ["Escrow Analysis"],
            "composite_score": 0.4,
            "signals": {"a": 1},
            "label_generated": False,
            "extraction": {"prompt": "v1"},
            "evidence": [],
        },
        {
            "candidate_id": sig,
            "domain": "escrow",
            "layer": "vocabulary",
            "kind": "concept",
            "label": "Escrow Analysis",
            "signature": sig,
            "status": "approved",  # proposals must not overwrite steward status
            "alt_labels": ["escrow analysis"],  # case-insensitive dup of EA? no — different
            "hidden_labels": ["EscrowDeficiency"],
            "source_forms": ["EscrowDeficiency"],
            "composite_score": 0.9,
            "signals": {"b": 2},
            "label_generated": True,
            "extraction": {"prompt": "v2"},
            "evidence": [],
        },
    ]
    states = fold_candidates(props, [], domain="escrow", layer="vocabulary")
    st = states[sig]
    assert st.status == "proposed"  # steward-owned; first proposal status kept
    assert "EA" in st.alt_labels
    assert "EscrowAnalysis" in st.hidden_labels
    assert "EscrowDeficiency" in st.hidden_labels
    assert "Escrow Analysis" in st.source_forms
    assert "EscrowDeficiency" in st.source_forms
    assert st.composite_score == 0.9
    assert st.signals == {"b": 2}
    assert st.extraction == {"prompt": "v2"}
    assert st.label_generated is True
    d = st.to_dict()
    assert d["composite_score"] == 0.9
    assert d["source_forms"]


# ------------------------------- SemVer -----------------------------------
def test_bump_semver_levels() -> None:
    assert bump_semver("0.0.0", "minor") == "0.1.0"
    assert bump_semver("1.2.3", "patch") == "1.2.4"
    assert bump_semver("1.2.3", "minor") == "1.3.0"
    assert bump_semver("1.2.3", "major") == "2.0.0"
    with pytest.raises(ValueError):
        bump_semver("1.0.0", "nope")


def test_classify_change() -> None:
    def _cand(kind: str, label: str, status: str = "approved") -> CandidateState:
        return CandidateState(
            candidate_id=label,
            domain="d",
            kind=kind,
            label=label,
            normalized_label=normalize_label(label),
            signature=label,
            status=status,
        )

    # Only a synonym added -> patch.
    assert classify_change([_cand("synonym_add", "aka wire")], {"escrow analysis"}) == "patch"
    # A brand-new concept -> minor.
    assert classify_change([_cand("concept", "New Concept")], {"escrow analysis"}) == "minor"
    # A modify renaming an existing concept -> major.
    assert (
        classify_change([_cand("concept", "Renamed", status="modified")], {"escrow analysis"})
        == "major"
    )


# -------------------------- decide revision lock --------------------------
def test_decide_revision_conflict(tmp_path: Path) -> None:
    arts = _store(tmp_path)
    register_domain(arts, "escrow")
    sig = signature("escrow", "concept", "Escrow Analysis")
    arts.append_proposal(
        ontology_repository_id("escrow"),
        {
            "candidate_id": sig,
            "domain": "escrow",
            "kind": "concept",
            "label": "Escrow Analysis",
            "signature": sig,
            "evidence": [{"page_id": "p1", "quote": "q", "quote_hash": "h"}],
        },
    )

    # First decision at revision 0 succeeds and advances to revision 1.
    out = decide(sig, "approve", reviewer="r", expected_revision=0, arts=arts)
    assert out["status"] == "approved"
    assert out["revision"] == 1

    # Replaying the stale expected_revision raises a 409-style conflict.
    with pytest.raises(RevisionConflict):
        decide(sig, "reject", reviewer="r", expected_revision=0, arts=arts)

    # Correct revision proceeds.
    out2 = decide(sig, "reject", reviewer="r", expected_revision=1, arts=arts)
    assert out2["status"] == "rejected"


def test_approve_then_publish_bumps_semver(tmp_path: Path) -> None:
    arts = _store(tmp_path)
    register_domain(arts, "escrow")
    sig = signature("escrow", "concept", "Escrow Analysis")
    arts.append_proposal(
        ontology_repository_id("escrow"),
        {
            "candidate_id": sig,
            "domain": "escrow",
            "kind": "concept",
            "label": "Escrow Analysis",
            "signature": sig,
            "evidence": [{"page_id": "p1", "quote": "q", "quote_hash": "h"}],
        },
    )
    decide(sig, "approve", reviewer="r", expected_revision=0, arts=arts)
    result = publish("escrow", reviewer="r", arts=arts)
    assert result["status"] == "ok"
    assert result["version"] == "0.1.0"  # first release with a new concept
    assert result["semver_change"] == "minor"
    approved = list_candidates("escrow", "approved", arts=arts)
    assert len(approved) == 1


# ------------------------- dry-run discovery (no net) ---------------------
def test_dry_run_discovery_writes_nothing(tmp_path: Path) -> None:
    arts = _store(tmp_path)
    arts.put_sop_page(
        "escrow/analysis.md",
        "# Escrow Analysis\n\nEscrow Analysis: a yearly review.\n"
        "If the shortage exceeds 1 month, then spread it over 12 months.\n",
    )
    arts.put_kv(
        "docs.crawl_manifest",
        {
            "crawl_hash": "abc",
            "pages": {
                "123": {
                    "path": "escrow/analysis.md",
                    "space_key": "ESCROW",
                    "title": "Escrow Analysis",
                }
            },
        },
    )

    report = asyncio.run(
        run_sop_to_ontology_discovery(
            {"domain": "escrow", "dry_run": True, "_arts": arts}
        )
    )
    assert report["status"] == "ok"
    assert report["dry_run"] is True
    assert report["section_count"] >= 1
    assert report["estimated_tokens"] > 0
    assert report["candidates_written"] == 0
    # No proposals and no domain index were written during a dry run.
    assert arts.read_proposals(ontology_repository_id("escrow")) == []
    assert (arts.get_kv("ontology.domains") or {}).get("domains") in (None, [])


def test_discovery_missing_manifest_fails(tmp_path: Path) -> None:
    arts = _store(tmp_path)
    report = asyncio.run(
        run_sop_to_ontology_discovery({"domain": "escrow", "dry_run": True, "_arts": arts})
    )
    assert report["status"] == "failed"
