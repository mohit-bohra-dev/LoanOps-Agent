"""Termhood scoring + queue cap."""

from __future__ import annotations

from packages.eakg.semantic.termhood import (
    CorpusStats,
    apply_queue_cap,
    nesting_pairs,
    score_candidates,
)


def test_c_value_prefers_nested_parent() -> None:
    stats = CorpusStats()
    # "annual escrow analysis" contains "escrow analysis"
    for _ in range(10):
        stats.add_document("annual escrow analysis for the year", in_domain=True)
    for _ in range(3):
        stats.add_document("escrow analysis only", in_domain=True)
    stats.add_document("the the the", in_domain=False)

    cands = [
        {"label": "annual escrow analysis", "normalized_label": "annual escrow analysis", "evidence": [{}]},
        {"label": "escrow analysis", "normalized_label": "escrow analysis", "evidence": [{}]},
        {"label": "the", "normalized_label": "the", "evidence": [{}]},
    ]
    score_candidates(cands, corpus_stats=stats)
    by = {c["normalized_label"]: c["composite_score"] for c in cands}
    assert by["annual escrow analysis"] > by["the"]
    assert cands[0]["signals"]["scoring_version"] == "termhood-v1"


def test_queue_cap_keeps_top() -> None:
    rows = [
        {"signature": "a", "composite_score": 1.0},
        {"signature": "b", "composite_score": 3.0},
        {"signature": "c", "composite_score": 2.0},
    ]
    kept = apply_queue_cap(rows, queue_cap=2)
    assert [k["signature"] for k in kept] == ["b", "c"]


def test_nesting_pairs() -> None:
    pairs = nesting_pairs(
        [
            {"normalized_label": "annual escrow analysis"},
            {"normalized_label": "escrow analysis"},
            {"normalized_label": "escrow"},
        ]
    )
    assert ("annual escrow analysis", "escrow analysis") in pairs
    assert ("escrow analysis", "escrow") in pairs
